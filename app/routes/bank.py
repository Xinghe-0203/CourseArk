"""答题缓存路由：统计、搜索、导入（内容、文件、旧版数据）、导出、删除与清空。"""

import shutil
import sqlite3
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .. import errors, paths, question_bank_manager
from ..errors import ApiError

router = APIRouter()


class QuestionBankImport(BaseModel):
    content: str = Field(min_length=1)
    format: str = "json"
    overwrite: bool = False
    preview_only: bool = False


class QuestionBankImportPath(BaseModel):
    """导入本机题库文件，路径模式与旧版导入共用预览和覆盖选项。"""
    path: str = Field(default="", max_length=1024)
    overwrite: bool = False
    preview_only: bool = False


@router.get("/api/question-bank/stats")
def bank_stats(days: int = Query(default=7, ge=1, le=365)):
    return question_bank_manager.stats(days)


@router.delete("/api/question-bank")
def bank_clear():
    """仅清空当前数据目录中的答题缓存。"""
    return {"deleted": question_bank_manager.clear_cache()}


@router.get("/api/question-bank/search")
def bank_search(q: str = "", question_type: str = "",
                limit: int = Query(default=50, ge=1, le=200),
                offset: int = Query(default=0, ge=0)):
    return question_bank_manager.search(q, question_type, limit, offset)


@router.get("/api/question-bank/source")
def bank_source():
    """按需统计旧版题库中的可导入记录。"""
    return question_bank_manager.source_info()


def _import_db_path(db_path: str, overwrite: bool, preview_only: bool, *, uploaded=False, legacy=False):
    try:
        if preview_only:
            records = question_bank_manager.read_db_records(db_path, uploaded=uploaded)
            preview = question_bank_manager.preview_records(records)
            preview["current_total"] = question_bank_manager._count_rows()
            return preview
        if legacy:
            return question_bank_manager.import_from_source(overwrite=overwrite)
        return question_bank_manager.import_from_db_file(db_path, overwrite, uploaded=uploaded)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="未找到题库文件") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(status_code=400, detail="无法读取题库，请检查文件格式和访问权限") from None


@router.post("/api/question-bank/import-source")
def bank_import_source(payload: QuestionBankImportPath):
    return _import_db_path(paths.SOURCE_QUESTION_BANK, payload.overwrite, payload.preview_only, legacy=True)


def _import_uploads(uploads, overwrite, preview_only):
    """只接受同一个主库的辅助文件，磁盘路径不使用上传的文件名。"""
    if not uploads:
        raise HTTPException(status_code=400, detail="缺少上传文件")
    files = {}
    for upload in uploads:
        name = upload.filename.replace("\\", "/").split("/")[-1].casefold()
        if not name or name.startswith(".") or name in files:
            raise HTTPException(status_code=400, detail="文件名为空或重复，请重新选择题库文件")
        files[name] = upload
    bases = [name for name in files if not name.endswith(("-wal", "-shm"))]
    if len(bases) != 1:
        raise HTTPException(status_code=400, detail="请一次选择一个题库主文件（.db）及其辅助文件")
    base = bases[0]
    if set(files) - {base, base + "-wal", base + "-shm"}:
        raise HTTPException(status_code=400, detail="辅助文件与题库主文件名称不匹配")
    with tempfile.TemporaryDirectory(prefix="courseark-upload-") as directory:
        for suffix in ("", "-wal"):
            if upload := files.get(base + suffix):
                with (Path(directory) / ("bank.db" + suffix)).open("wb") as handle:
                    shutil.copyfileobj(upload.file, handle, length=1024 * 1024)
        result = _import_db_path(str(Path(directory) / "bank.db"), overwrite, preview_only, uploaded=True)
        if base + "-wal" not in files:
            result["wal_warning"] = "如果主文件旁有同名的 -wal 文件，请一并选择，以免遗漏最近写入的题目。"
        return result


@router.post("/api/question-bank/import-db")
async def bank_import_db(request: Request):
    """上传和路径导入均在线程池中处理 SQLite 和磁盘操作，保持事件流响应。"""
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        async with request.form(max_files=3) as form:
            uploads = [item for item in form.getlist("file") if getattr(item, "filename", "")]
            overwrite = str(form.get("overwrite", "")).lower() in ("1", "true", "on", "yes")
            preview = str(form.get("preview_only", "")).lower() in ("1", "true", "on", "yes")
            return await run_in_threadpool(_import_uploads, uploads, overwrite, preview)

    try:
        body = await request.json()
    except ValueError:
        raise ApiError(400, "请求内容不是合法的 JSON", code="invalid_json")
    if not isinstance(body, dict):
        raise ApiError(400, "请求内容应是 JSON 对象（包含 path / overwrite / preview_only 字段）",
                       code="invalid_json")
    try:
        payload = QuestionBankImportPath(**body)
    except ValidationError as exc:
        # 手工解析的请求体不经过 FastAPI 的参数校验，这里转成同构的 422
        return errors.validation_response(422, exc.errors())
    if not payload.path:
        raise ApiError(400, "请提供题库文件路径或上传文件", code="missing_field",
                       action="在表单里填写服务器上的题库 .db 文件路径，或改用「上传文件」")
    return await run_in_threadpool(_import_db_path, payload.path, payload.overwrite, payload.preview_only)


@router.get("/api/question-bank/export")
def bank_export(format: str = "json"):
    if format == "csv":
        content = question_bank_manager.export_csv()
        return Response(
            content="\ufeff" + content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="question_bank.csv"'},
        )
    return Response(
        content=question_bank_manager.export_json(),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="question_bank.json"'},
    )


@router.post("/api/question-bank/import")
def bank_import(payload: QuestionBankImport):
    if payload.format not in ("json", "csv"):
        raise HTTPException(status_code=400, detail="format 必须是 json 或 csv")
    if payload.preview_only:
        return question_bank_manager.preview_import(payload.content, payload.format)
    return question_bank_manager.commit_import(payload.content, payload.format,
                                               payload.overwrite)


@router.delete("/api/question-bank/anomalies")
def bank_clean_anomalies():
    """删除疑似字体加密残留的缓存（乱码答案/题干）"""
    return {"deleted": question_bank_manager.clean_anomalies()}


@router.delete("/api/question-bank/{question_hash}")
def bank_delete(question_hash: str):
    if not question_bank_manager.delete_by_hash(question_hash):
        raise HTTPException(status_code=404, detail="题目不存在")
    return {"ok": True}
