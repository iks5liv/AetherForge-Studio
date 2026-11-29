"""Background QThread jobs for AetherForge Studio.

All network operations run in dedicated threads with their own asyncio event
loop.  This keeps the Qt event loop responsive even while a 4K video is being
polled and streamed in the background.

The workers deliberately do not format provider errors: the universal client
already produces a human-readable message that keeps the server's own text
(``HTTP 402: ...``, moderation reasons, validation details).  This module only
truncates it for the InfoBar, writes the full traceback to the application log
and forwards the same text through the ``log`` signal for diagnostics.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from .database import Database
from .i18n import tr
from .model_discovery import DiscoveryResult, ModelDiscovery, ModelInfo, ping_endpoint
from .opencode_harvester import Credential, HarvestResult, OpenCodeHarvester
from .universal_client import (
    GenerationCancelled,
    GenerationError,
    GenerationResult,
    UniversalClient,
)


LOGGER = logging.getLogger("aetherforge.workers")

MAX_ERROR_CHARS = 4000


def _short_error(exc: BaseException) -> str:
    message = str(exc).strip() or type(exc).__name__
    message = message.replace("\r", " ").replace("\n", " ")
    return message[:MAX_ERROR_CHARS]


class AsyncJobThread(QThread):
    """Base class that runs one coroutine in a private asyncio loop."""

    progress = Signal(str, int)
    log = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, label: str = "", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.job_label = label or tr("Задача")
        self.job_id = f"job_{int(time.time() * 1000)}_{id(self):x}"
        self._cancel_requested = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[Any] | None = None
        self.started_at = time.time()

    @property
    def cancelled(self) -> bool:
        return self._cancel_requested.is_set()

    def cancel(self) -> None:
        self._cancel_requested.set()
        loop = self._loop
        task = self._task
        if loop is not None and task is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass

    def _check_cancel(self) -> bool:
        return self._cancel_requested.is_set()

    def _emit_progress(self, message: str, value: int) -> None:
        self.progress.emit(str(message), int(value))

    def _emit_failure(self, text: str, *, cancelled: bool = False) -> None:
        payload = text.strip() or tr("Задача завершилась с ошибкой.")
        self.log.emit(payload)
        if cancelled:
            LOGGER.info("Задача отменена: %s", self.job_label)
        else:
            LOGGER.error("Задача не выполнена (%s): %s", self.job_label, payload)
        self.failed.emit(payload)

    async def run_async(self) -> Any:
        raise NotImplementedError

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            self._task = loop.create_task(self.run_async())
            result = loop.run_until_complete(self._task)
            if not self.cancelled:
                self.succeeded.emit(result)
        except asyncio.CancelledError:
            self._emit_failure(tr("Задача отменена."), cancelled=True)
        except GenerationCancelled as exc:
            self._emit_failure(_short_error(exc), cancelled=True)
        except Exception as exc:
            if self.cancelled:
                self._emit_failure(tr("Задача отменена."), cancelled=True)
            else:
                LOGGER.exception("Непредвиденная ошибка задачи: %s", self.job_label)
                self._emit_failure(_short_error(exc))
        finally:
            self._task = None
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
            except Exception:
                LOGGER.debug("Не удалось остановить оставшиеся задачи", exc_info=True)
            self._loop = None
            try:
                loop.close()
            except Exception:
                pass


class HarvestWorker(AsyncJobThread):
    def __init__(self, project_root: str | Path, parent: QObject | None = None) -> None:
        super().__init__(tr("Перехват ключей OpenCode"), parent)
        self.project_root = Path(project_root)

    async def run_async(self) -> HarvestResult:
        self._emit_progress(
            tr("Сканирование конфигураций OpenCode и системного окружения…"), 5
        )
        result = await asyncio.to_thread(OpenCodeHarvester(self.project_root).harvest)
        self._emit_progress(tr("Сканирование завершено"), 100)
        return result


class DiscoveryWorker(AsyncJobThread):
    def __init__(self, credential: Credential, parent: QObject | None = None) -> None:
        super().__init__(tr("Каталог моделей: {}").format(credential.provider), parent)
        self.credential = credential

    async def run_async(self) -> DiscoveryResult:
        engine = ModelDiscovery()

        def callback(message: str, value: int) -> None:
            self._emit_progress(message, value)
            if self.cancelled:
                raise GenerationCancelled(tr("Загрузка каталога отменена."))

        result = await engine.discover(self.credential, callback)
        self._emit_progress(tr("Каталог обработан"), 100)
        return result


class GenerationWorker(AsyncJobThread):
    saved = Signal(list)

    def __init__(
        self,
        credential: Credential,
        model: ModelInfo,
        prompt: str,
        negative_prompt: str,
        params: dict[str, Any],
        count: int,
        reference_path: str | Path | None,
        last_frame_path: str | Path | None,
        output_dir: str | Path,
        database: Database,
        parent: QObject | None = None,
    ) -> None:
        label = f"{tr('Видео') if model.category == 'video' else tr('Фото')}: {model.name}"
        super().__init__(label, parent)
        self.credential = credential
        self.model = model
        self.prompt = prompt
        self.negative_prompt = negative_prompt
        self.params = dict(params)
        self.count = count
        self.reference_path = reference_path
        self.last_frame_path = last_frame_path
        self.output_dir = Path(output_dir)
        self.database = database

    async def run_async(self) -> GenerationResult:
        client = UniversalClient(
            credential=self.credential,
            output_dir=self.output_dir,
            progress=self._emit_progress,
            cancel_check=self._check_cancel,
        )
        self.log.emit(
            f"Старт: {self.model.id} · провайдер {self.credential.provider} · "
            f"движок {client._effective_engine(self.model)}"
        )
        if self.model.category == "video":
            result = await client.generate_video(
                model=self.model,
                prompt=self.prompt,
                negative_prompt=self.negative_prompt,
                params=self.params,
                first_frame=self.reference_path,
                last_frame=self.last_frame_path,
            )
        else:
            result = await client.generate_image(
                model=self.model,
                prompt=self.prompt,
                negative_prompt=self.negative_prompt,
                params=self.params,
                reference_path=self.reference_path,
                count=self.count,
            )
        self.log.emit(
            f"Ответ получен: {len(result.outputs)} файл(ов) · "
            f"endpoint {result.endpoint or 'неизвестен'} · {result.elapsed:.1f} с"
        )
        self._emit_progress(tr("Сохранение в медиатеку…"), 98)
        saved_ids: list[int] = []
        for output in result.outputs:
            meta = dict(output.meta or {})
            meta.update(
                {
                    "elapsed": round(result.elapsed, 3),
                    "endpoint": result.endpoint,
                    "raw": result.raw,
                }
            )
            record = {
                "kind": output.kind,
                "file_path": output.path,
                "mime": output.mime,
                "prompt": result.prompt,
                "negative_prompt": result.negative_prompt,
                "model_id": result.model_id,
                "model_name": result.model_name,
                "provider": result.provider,
                "params": result.params,
                "seed": result.seed,
                "width": output.width,
                "height": output.height,
                "duration": output.duration,
                "meta": meta,
            }
            try:
                media_id = self.database.add_media(record)
                output.db_id = media_id
                saved_ids.append(media_id)
            except Exception as exc:
                output.meta["db_error"] = _short_error(exc)
                LOGGER.exception("Не удалось сохранить запись медиатеки: %s", output.path)
        if saved_ids:
            self.saved.emit(saved_ids)
        self._emit_progress(tr("Готово"), 100)
        return result


class PromptEnhanceWorker(AsyncJobThread):
    def __init__(
        self,
        credential: Credential,
        text_model: ModelInfo,
        prompt: str,
        mode: str,
        output_dir: str | Path,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(tr("AI-улучшение промпта"), parent)
        self.credential = credential
        self.text_model = text_model
        self.prompt = prompt
        self.mode = mode
        self.output_dir = Path(output_dir)

    async def run_async(self) -> str:
        self._emit_progress(tr("Анализ сцены…"), 10)
        client = UniversalClient(
            credential=self.credential,
            output_dir=self.output_dir,
            progress=self._emit_progress,
            cancel_check=self._check_cancel,
        )
        self._emit_progress(tr("Текстовая LLM переписывает промпт…"), 35)
        text = await client.enhance_prompt(self.text_model, self.prompt, self.mode)
        self._emit_progress(tr("Промпт улучшен"), 100)
        return text


class PingWorker(AsyncJobThread):
    def __init__(self, credential: Credential, parent: QObject | None = None) -> None:
        super().__init__(tr("Проверка подключения: {}").format(credential.provider), parent)
        self.credential = credential

    async def run_async(self) -> dict[str, Any]:
        self._emit_progress(tr("Проверка шлюза…"), 20)
        result = await ping_endpoint(self.credential)
        self._emit_progress(tr("Проверка завершена"), 100)
        return result


class JobManager(QObject):
    jobsChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._jobs: dict[str, dict[str, Any]] = {}

    def submit(self, worker: AsyncJobThread) -> None:
        record = {
            "id": worker.job_id,
            "label": worker.job_label,
            "progress": 0,
            "message": tr("Запуск…"),
            "started": worker.started_at,
            "worker": worker,
        }
        self._jobs[worker.job_id] = record
        worker.progress.connect(
            lambda message, value, job_id=worker.job_id: self._on_progress(
                job_id, message, value
            )
        )
        worker.finished.connect(
            lambda job_id=worker.job_id: self._on_finished(job_id)
        )
        worker.start()
        self.jobsChanged.emit()

    def _on_progress(self, job_id: str, message: str, value: int) -> None:
        record = self._jobs.get(job_id)
        if record is None:
            return
        if record["progress"] != value or record["message"] != message:
            record["progress"] = value
            record["message"] = message
            self.jobsChanged.emit()

    def _on_finished(self, job_id: str) -> None:
        record = self._jobs.pop(job_id, None)
        if record is not None:
            worker = record.get("worker")
            if isinstance(worker, QThread):
                worker.deleteLater()
        self.jobsChanged.emit()

    def cancel(self, job_id: str) -> bool:
        record = self._jobs.get(job_id)
        if record is None:
            return False
        worker = record.get("worker")
        if isinstance(worker, AsyncJobThread):
            worker.cancel()
            return True
        return False

    @property
    def active_count(self) -> int:
        return len(self._jobs)

    def jobs(self) -> list[dict[str, Any]]:
        return [
            {
                "id": record["id"],
                "label": record["label"],
                "progress": record["progress"],
                "message": record["message"],
                "started": record["started"],
            }
            for record in self._jobs.values()
        ]

    def cancel_all(self, wait_ms_per_job: int = 3000) -> bool:
        records = list(self._jobs.values())
        for record in records:
            worker = record.get("worker")
            if isinstance(worker, AsyncJobThread):
                worker.cancel()
        all_stopped = True
        for record in records:
            worker = record.get("worker")
            if isinstance(worker, QThread) and worker.isRunning():
                if not worker.wait(wait_ms_per_job):
                    all_stopped = False
        return all_stopped

    def shutdown(self) -> None:
        for record in list(self._jobs.values()):
            worker = record.get("worker")
            if isinstance(worker, AsyncJobThread):
                worker.cancel()
                worker.wait(1500)
            elif isinstance(worker, QThread):
                worker.wait(1500)
        self._jobs.clear()
