"""日志排查工具不得输出原文或访问数据文件。"""

import json

from tools import audit_logs


def test_audit_counts_distinct_lines_and_files_without_disclosing_input(tmp_path, capsys):
    path = tmp_path / "private-directory"
    path.mkdir()
    (path / "private-user.log").write_text(
        "状态码 403，已冷却，重复 403 拒绝访问\n"
        "HTTP 403，平台要求人工验证 private-message\n"
        "ConnectionResetError [WinError 10054]\n"
        "task-14039188\n", encoding="utf-8-sig")
    (path / "second.LOG").write_bytes(b"HTTP 429\xff\nGET getaddrinfo failed\nHTTP 403\n")
    (path / "accounts.json").write_text("HTTP 403", encoding="utf-8")
    assert audit_logs.main(["--logs", str(path), "--logs", str(path), "--json"]) == 0
    output = capsys.readouterr().out
    assert "private" not in output and "14039188" not in output
    reports = json.loads(output)
    assert list(reports) == ["input-1"]
    report = reports["input-1"]
    assert (report["files"], report["lines"], report["read_errors"]) == (2, 7, 0)
    assert report["markers"]["http_403"] == {"files": 2, "lines": 3}
    assert report["markers"]["reset"] == {"files": 1, "lines": 1}
    assert report["markers"]["dns"]["lines"] == 1
    assert report["markers"]["http_429"]["lines"] == 1
    assert report["markers"]["verification"]["lines"] == 1


def test_audit_configured_path_is_isolated_and_unreadable_input_is_visible(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AUTOCXWEBUI_DATA_DIR", str(tmp_path))
    assert audit_logs.sources([]) == [("configured", tmp_path / "logs")]
    assert audit_logs.main([]) == 1
    output = capsys.readouterr().out
    assert "读取错误 1 次" in output and str(tmp_path) not in output
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "entry.log").write_text("SSLEOFError\n平台没有返回题目内容\n", encoding="utf-8")
    assert audit_logs.main([]) == 0
    output = capsys.readouterr().out
    assert "TLS 连接中断" in output and "题目内容为空" in output and "entry.log" not in output
