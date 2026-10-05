"""Brief §12: security and privacy: encryption of lecture data, the privacy model, local-only AI,
tenant isolation, and the learner's own data (export and deletion)."""
import sqlite3

from conftest import ready_sample
from platform_core import config, crypto


def _raw(service: str, sql: str, *args):
    con = sqlite3.connect(config.db_path(service))
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def test_lecture_text_and_study_kit_are_encrypted_at_rest(new_user):
    client = new_user("sealed")
    lesson = ready_sample(client)
    segments, analysis, notes = _raw("learning", "SELECT segments, analysis, notes_md FROM lessons WHERE id=?", lesson["id"])[0]
    for value in (segments, analysis, notes):
        assert value.startswith(crypto.PREFIX)
    assert "overfitting" not in (segments + analysis + notes).lower()          # nothing readable on disk
    assert "overfitting" in crypto.decrypt_text(analysis, "lecture").lower()  # under its own key
    assert lesson["analysis"]["concepts"] and lesson["segments"]               # and the API reads it as before
