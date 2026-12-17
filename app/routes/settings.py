"""设置与预设路由。"""

import time

from fastapi import APIRouter, Body
from fastapi.responses import Response

from .. import llm_check, settings
from ..errors import ApiError
from ..task_model import FEATURE_LABELS
from .. import main

router = APIRouter()


def _settings_view(snapshot=None):
    data = settings.masked(snapshot)
    data["features"] = [{"key": key, "label": FEATURE_LABELS[key]}
                        for key in FEATURE_LABELS]
    data["storage"] = {**data.get('storage', {}), **settings.storage_info()}
    data["source_config"] = settings.source_config_info(inspect_content=False)
    return data


@router.get("/api/settings")
def get_settings():
    return _settings_view()


@router.patch("/api/settings")
def patch_settings(payload: dict = Body(default={})):
    """
    局部更新设置。

    类型/格式错误 → 400 invalid_setting（field 指出出错字段，界面定位到输入框）；
    取值被自动钳制或恢复默认时不报错，而是在响应顶层 adjustments 里回执。
    """
    try:
        return _settings_view(settings.apply_updates(payload))
    except settings.SettingsValidationError as exc:
        raise ApiError(400, exc.message, code="invalid_setting", field=exc.path,
                       action="请修改该字段后重新保存")


def _as_flag(value, default: bool) -> bool:
    """请求体里的开关可能是 true / "true" / 1；bool("false") 会得到 True，这里按字面解析。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@router.post("/api/settings/import-source")
def import_settings_from_source(payload: dict = Body(default={})):
    """从源 CLI 的 config.yml 导入 LLM/题库/请求参数并持久化到本地数据库"""
    only_empty = _as_flag(payload.get("only_empty"), True)
    return settings.import_from_source_config(only_empty=only_empty)


@router.get("/api/settings/export")
def export_settings():
    return Response(
        content=settings.export_json(),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="webui-settings.json"'},
    )


@router.post("/api/settings/import")
def import_settings(payload: dict = Body(default={})):
    content = payload.get("content")
    if not content or not isinstance(content, str):
        raise ApiError(400, "缺少要导入的设置内容（content 字段）", code="invalid_json",
                       action="请选择此前导出的设置 JSON 文件")
    try:
        return _settings_view(settings.import_json(content))
    except ValueError as exc:
        raise ApiError(400, str(exc), code="invalid_json",
                       action="请确认选择的是本应用导出的设置 JSON 文件")


@router.post("/api/settings/llm/test")
def test_llm_connection(payload: main.LLMTestRequest):
    """
    测试 AI 接口是否可用（发一个最小请求）。

    请求里的字段优先，留空的用已保存的值——可以先填好点测试，确认能通再保存。
    响应里绝不回传 API Key。
    """
    saved = settings.load().get("llm", {}) or {}
    try:
        timeout = min(float(saved.get("timeout") or 20), 30)
    except (TypeError, ValueError):
        timeout = 20
    return llm_check.test_connection(
        base_url=payload.base_url.strip() or str(saved.get("base_url") or ""),
        api_key=payload.api_key.strip() or str(saved.get("api_key") or ""),
        model=payload.model.strip() or str(saved.get("model") or ""),
        timeout=timeout)


@router.get("/api/presets")
def list_presets():
    return {"items": [main._preset_view(row) for row in main.db.list_presets()]}


@router.post("/api/presets", status_code=201)
def create_preset(payload: main.PresetCreate):
    preset_id = payload.id or ("preset-" + str(int(time.time() * 1000)))
    row = main.db.upsert_preset(preset_id, payload.name, payload.params)
    return main._preset_view(row)


@router.delete("/api/presets/{preset_id}")
def delete_preset(preset_id: str):
    if not main.db.delete_preset(preset_id):
        raise ApiError(404, "预设不存在", code="not_found")
    return {"ok": True}
