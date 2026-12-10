import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from test_execution import Script, answer
from test_runtime import setup_run

from research_agent.agent import run_agent
from research_agent.conversation import Message, include_pending, messages, submit
from research_agent.dashboard import state
from research_agent.models import Run
from research_agent.providers import ProviderFailure
from research_agent.storage import move_run, read_json, write_text
from research_agent.tools import ResearchTools
from research_agent.uploads import MAX_BYTES, Attachment, UploadError, extract


def attachment(name, content):
    return Attachment(filename=name, data=base64.b64encode(content).decode())


def pdf_bytes(encrypted=False, blank=False):
    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    if not blank:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(
            b"BT /F1 12 Tf 20 200 Td (Speaker A 00:01 Hello interview) Tj ET"
        )
        page[NameObject("/Contents")] = stream
    if encrypted:
        writer.encrypt("secret")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_formats_and_rejections():
    doc = Document()
    doc.add_paragraph("Speaker A 00:01")
    doc.add_paragraph("Second paragraph")
    out = BytesIO()
    doc.save(out)
    for name, raw in [
        ("notes.txt", b"Speaker A 00:01\n\nHello"),
        ("notes.md", b"# Interview\nSpeaker A"),
        ("notes.docx", out.getvalue()),
        ("notes.pdf", pdf_bytes()),
    ]:
        original, text, kind, limitations = extract(attachment(name, raw))
        assert original == raw and "Speaker A" in text
        if kind == "pdf":
            assert "[Page 1]" in text
        if kind == "docx":
            assert "\n\nSecond paragraph" in text
    for name, raw in [
        ("bad.csv", b"a"),
        ("huge.txt", b"a" * (MAX_BYTES + 1)),
        ("bad.txt", b"\xff"),
        ("bad.docx", b"broken"),
        ("blank.pdf", pdf_bytes(blank=True)),
        ("locked.pdf", pdf_bytes(encrypted=True)),
    ]:
        with pytest.raises(UploadError):
            extract(attachment(name, raw))


def test_durable_citations_titles_versions_and_isolation(tmp_path):
    (tmp_path / "runs").mkdir()
    directory, run, _, pages = setup_run(tmp_path / "runs")
    from research_agent.storage import save_run

    save_run(directory, run)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    message = Message(
        id="upload",
        attachments=[attachment("../../interview.txt", b"A: Hello\nB: Uncertain")],
    )
    assert submit(directory, message)
    assert not submit(directory, message)
    assert len(messages(directory)) == 1
    entry = messages(directory)[0]["attachments"][0]
    assert entry["source_id"] == "S1"
    assert "A: Hello" not in str(
        read_json(directory, include_pending(directory, [])[-1])
    )
    assert tools.artifacts.read_document(entry["reference"], 0, 3)["next_offset"] == 3
    tools.artifacts.write_document("profile.md", "Interview account [S1]")
    metadata_path = entry["reference"].replace(".md", ".json")
    before = read_json(directory, metadata_path)
    tools.sources.title_source("S1", "Discovery interview")
    after = read_json(directory, metadata_path)
    assert {k: v for k, v in before.items() if k != "title"} == {
        k: v for k, v in after.items() if k != "title"
    }
    assert state(directory)["sources"][0]["title"] == "Discovery interview"
    assert tools.sources.validate_artifacts()
    with pytest.raises(ValueError):
        submit(
            directory,
            Message(
                id="upload",
                attachments=[attachment("../../interview.txt", b"different")],
            ),
        )
    submit(
        directory,
        Message(
            id="second",
            text="Summarize only",
            attachments=[attachment("../../interview.txt", b"different")],
        ),
    )
    assert len(tools.sources.source_index()) == 2
    move_run(tmp_path / "runs", tmp_path / "trash", run.run_id)
    move_run(tmp_path / "trash", tmp_path / "runs", run.run_id)
    fresh = ResearchTools(directory, run.inputs, run.settings, pages, run)
    fresh.sources.validate_citations("[S1] [S2]")
    assert len(fresh.artifacts.list_documents()["source_details"]) == 2
    local = directory / entry["reference"]
    local.write_text("tampered")
    with pytest.raises(ValueError, match="integrity"):
        fresh.sources.validate_artifacts()


def test_web_upload_registration_race(tmp_path):
    directory, run, _, pages = setup_run(tmp_path)
    from research_agent.storage import save_run

    save_run(directory, run)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(
            submit,
            directory,
            Message(id="one", attachments=[attachment("a.txt", b"interview")]),
        )
        b = pool.submit(tools.sources.read_page, run.inputs.company_url)
        assert a.result()
        b.result()
    index = tools.sources.source_index()
    assert set(index) == {"S1", "S2"} and len(set(index.values())) == 2
    tools.sources.validate_citations("[S1] [S2]")


@pytest.mark.parametrize("legacy_attempt", [False, True])
def test_stopped_timeout_explicit_resume(tmp_path, legacy_attempt):
    directory, run, _, pages = setup_run(tmp_path)
    from research_agent.storage import save_run

    save_run(directory, run)
    tools = ResearchTools(directory, run.inputs, run.settings, pages, run)

    class StopTimeout:
        def generate(self, request):
            write_text(directory, "conversation/stop", "")
            raise ProviderFailure("timed out", True, 0)

    run_agent(directory, run, StopTimeout(), tools)
    assert run.status == "stopped"
    if legacy_attempt:
        from research_agent.storage import save_json

        record = read_json(directory, "debug/call-0001.attempt-1.json")
        record.pop("retryable")
        save_json(directory, "debug/call-0001.attempt-1.json", record)
    first = (directory / "debug/call-0001.attempt-1.json").read_bytes()
    # Explicit CLI resume clears stop under the lock before calling run_agent.
    (directory / "conversation/stop").unlink()
    reopened = Run.model_validate(read_json(directory, "run.json"))
    model = Script(answer())
    run_agent(directory, reopened, model, tools)
    assert len(model.requests) == 1 and reopened.model_calls == 1
    assert (directory / "debug/call-0001.attempt-1.json").read_bytes() == first
    assert (
        read_json(directory, "debug/call-0001.attempt-2.json")["status"] == "response"
    )
    run_agent(directory, reopened, Script(), tools)


def test_active_worker_receives_upload_at_next_boundary(tmp_path, monkeypatch):
    import threading

    from test_execution import call, fake_workspace, join_workers

    from research_agent.storage import save_run

    directory, run, _, pages = setup_run(tmp_path)
    save_run(directory, run)
    entered, release = threading.Event(), threading.Event()

    class Blocking(Script):
        def generate(self, request):
            if not self.requests:
                entered.set()
                assert release.wait(5)
            return super().generate(request)

    model = Blocking(
        call("list_documents", {}), answer("Acknowledged; no profile update.")
    )
    manager = fake_workspace(monkeypatch, tmp_path, model, pages)
    manager.resume(run.run_id)
    assert entered.wait(5)
    message = Message(
        id="attached",
        text="Read this later; do not update the profile.",
        attachments=[attachment("interview.txt", b"Client: A claim.")],
    )
    try:
        manager.receive(run.run_id, message)
        manager.receive(run.run_id, message)
        assert len(messages(directory)) == 1
    finally:
        release.set()
    join_workers(manager, run.run_id)
    assert len(model.requests) == 2
    assert "interview.txt" not in str(model.requests[0])
    assert "interview.txt" in str(model.requests[1])
    assert "Client: A claim." not in str(model.requests[1])
    assert messages(directory)[0]["request"] == 2
    assert not (directory / "profile.md").exists()
    assert len(state(directory)["sources"]) == 1


def test_failed_multi_upload_is_not_acknowledged_or_partially_registered(tmp_path):
    directory, _, _, _ = setup_run(tmp_path)
    with pytest.raises(UploadError):
        submit(
            directory,
            Message(
                id="bad",
                attachments=[
                    attachment("ok.txt", b"Hello"),
                    attachment("bad.pdf", b"broken"),
                ],
            ),
        )
    assert messages(directory) == []
    assert not (directory / "source_index.json").exists()
