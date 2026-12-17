"""父子进程之间的单次 UTF-8 作业。结果沿 stdout JSON Lines 返回。"""
import json
import math

JOB_KINDS = ("task", "sync", "session", "catalog")
MAX_JOB_BYTES = 4 * 1024 * 1024


def _finite_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("无效的数值")
    return value


def decode_object(text):
    """管道仅接收标准 JSON 对象，超范围数字也不能进入事件或任务状态。"""
    try:
        if isinstance(text, bytes):
            text = text.decode("utf-8")
        value = json.loads(text, parse_constant=_finite_number, parse_float=_finite_number)
    except (TypeError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def encode_job(job: dict) -> bytes:
    if not isinstance(job, dict):
        raise ValueError("作业必须是对象")
    packet = json.dumps(job, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(packet) > MAX_JOB_BYTES:
        raise ValueError("作业数据过大")
    return packet


def read_job(stream) -> dict:
    packet = stream.read(MAX_JOB_BYTES + 1)
    if len(packet) > MAX_JOB_BYTES:
        raise ValueError("作业数据过大")
    job = decode_object(packet)
    if job is None:
        raise ValueError("无法解析作业数据")
    return job
