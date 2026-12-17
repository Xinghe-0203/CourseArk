"""导入预览、覆盖和事务在大批量及错误输入下的约束。"""
import json
import sqlite3

import pytest

from app import paths, question_bank_manager as bank, settings
from courseark.answers.cache import QuestionBank


@pytest.mark.parametrize("overwrite,answer", [(False, "A"), (True, "B")])
def test_preview_matches_batch_duplicates(sandbox, overwrite, answer):
    text = json.dumps([{"question_text": "题目", "answer": key} for key in ("A", "B")])
    preview = bank.preview_import(text)
    assert (preview["parsed"], preview["new"], preview["duplicate"]) == (2, 1, 1)
    result = bank.commit_import(text, overwrite=overwrite)
    assert (result["imported"], result["updated"], result["skipped"]) == (1, 0, 1)
    assert bank.search("题目")["items"][0]["answer"] == answer
    again = bank.commit_import(text, overwrite=overwrite)
    assert (again["imported"], again["updated"], again["skipped"]) == (
        0, int(overwrite), 2 - int(overwrite)
    )


def test_import_preserves_parser_and_transaction_errors(sandbox):
    conn = bank._connect()
    try:
        conn.execute("""CREATE TRIGGER reject_row BEFORE INSERT ON question_cache
                        WHEN NEW.question_text='second' BEGIN SELECT RAISE(ABORT, 'simulated'); END""")
    finally:
        conn.close()
    payload = json.dumps([
        {"question_text": "first", "answer": "A"},
        {"question_text": "second", "answer": "B"},
        {"question_text": "broken", "answer": "A", "created_at": "NaN"},
    ])
    result = bank.commit_import(payload)
    assert result["error_count"] == 2 and result["imported"] == 0
    assert "回滚" in result["errors"][0] and "第3条" in result["errors"][1]
    assert bank.search()["total"] == 0


def test_no_per_record_query_for_repeated_large_import(sandbox, monkeypatch):
    sql = []
    connect = bank._connect

    def trace():
        conn = connect()
        conn.set_trace_callback(sql.append)
        return conn

    monkeypatch.setattr(bank, "_connect", trace)
    rows = [{"question_text": str(index), "answer": "A"} for index in range(1201)]
    records, errors = bank.parse_import(json.dumps(rows))
    assert not errors
    assert bank.merge_records(records)["imported"] == len(rows)
    sql.clear()
    assert bank.merge_records(records)["skipped"] == len(rows)
    assert len([query for query in sql if query.lstrip().upper().startswith("SELECT")]) == 3
    assert not any(query.lstrip().upper().startswith("INSERT") for query in sql)


@pytest.mark.parametrize("metadata", [
    {"created_at": "Infinity"}, {"created_at": -1}, {"hit_count": {}},
    {"hit_count": 2**64}, {"hit_count": -1},
])
def test_metadata_errors_are_bounded_and_do_not_hide_valid_rows(sandbox, metadata):
    row = {"question_text": "subject", "answer": "A"}
    result = bank.commit_import(json.dumps([{**row, **metadata}, row]))
    assert result["error_count"] == 1
    assert result["imported"] == 1


def test_csv_bom_roundtrip_and_broken_csv(sandbox):
    result = bank.commit_import("\ufeffquestion_text,answer\nhello,A", fmt="csv")
    assert result["imported"] == 1
    assert bank.preview_import("\ufeff" + bank.export_csv(), "csv")["duplicate"] == 1
    rows, errors = bank.parse_import('question_text,answer\n"broken,A', "csv")
    assert not rows and errors


def test_cache_handles_both_empty_option_encodings(sandbox):
    cache = QuestionBank(paths.QUESTION_BANK_FILE)
    try:
        bank.commit_import(json.dumps([{"question_text": "first", "answer": "A"}]))
        assert cache.lookup("first") == "A"
        cache.save("second", "判断题", "B")
        assert cache.lookup("second", []) == "B"
        assert cache.lookup("second", ["a", "b"]) is None
    finally:
        cache.close()


def test_worker_cache_close_never_commits_an_interrupted_batch(sandbox):
    cache = QuestionBank(paths.QUESTION_BANK_FILE)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            cache.batch_save([
                {"question_text": "first", "question_type": "test", "answer": "A"},
                {"question_text": "second", "question_type": None, "answer": "B"},
            ])
    finally:
        cache.close()
    assert bank.search()["total"] == 0


@pytest.mark.parametrize("names", [
    ["first.db", "other.db"], ["test.db", "other.db-wal"], ["test.db", "TEST.DB"],
])
def test_upload_rejects_unrelated_files_before_opening_database(app_client, names):
    files = [("file", (name, b"dummy", "application/octet-stream")) for name in names]
    response = app_client.post("/api/question-bank/import-db", files=files)
    assert response.status_code == 400
    assert "SQLite" not in response.text
    assert bank.search()["total"] == 0


def test_settings_page_does_not_read_legacy_secrets(app_client, monkeypatch):
    def unexpected():
        pytest.fail("ordinary requests must not parse a legacy configuration")

    monkeypatch.setattr(settings, "_read_source_config", unexpected)
    data = app_client.get("/api/settings").json()
    assert set(data["source_config"]) == {"path", "exists"}
