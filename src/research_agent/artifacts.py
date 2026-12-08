"""Research artifact validation, updates, and completion."""

from pydantic import JsonValue

from research_agent.errors import ToolInputError
from research_agent.models import (
    QuestionIndex,
)
from research_agent.sources import Sources
from research_agent.storage import local_path, read_json, save_json, write_text


class ResearchArtifacts:
    def __init__(self, sources: Sources) -> None:
        self.sources = sources
        self.directory = sources.directory

    def complete(self) -> bool:
        ready = self.sources.validate_artifacts()
        profile = local_path(self.directory, "profile.md")
        index = local_path(self.directory, "site_index.json")
        if self.sources.stage == "research":
            completion = local_path(self.directory, "research/completion.json")
            if not completion.exists():
                return False
            reason = read_json(self.directory, "research/completion.json").get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("Invalid saved research completion reason")
        if profile.exists():
            self.validate_profile(profile.read_text())
        questions = local_path(self.directory, "questions.json")
        if questions.exists():
            self.validate_questions(
                QuestionIndex.model_validate(
                    read_json(self.directory, "questions.json")
                ),
                finishing=self.sources.stage == "research",
            )
        return (
            questions.exists()
            and ready
            and profile.exists()
            and bool(profile.read_text().strip())
            and index.exists()
        )

    def validate_questions(
        self, index: QuestionIndex, *, finishing: bool = False
    ) -> QuestionIndex:
        index = index.model_copy(deep=True)
        ids = [q.id for q in index.questions]
        if len(ids) != len(set(ids)):
            raise ToolInputError("Question IDs must be unique")
        if index.active_question_id is not None and not any(
            q.id == index.active_question_id and q.status == "open"
            for q in index.questions
        ):
            raise ToolInputError("Active question must exist and be open")
        sources = self.sources.source_index()
        previous = {}
        if local_path(self.directory, "questions.json").exists():
            previous = {
                q.id: q
                for q in QuestionIndex.model_validate(
                    read_json(self.directory, "questions.json")
                ).questions
            }
        missing = set(previous) - set(ids)
        if missing:
            raise ToolInputError(
                "Existing questions cannot be removed: "
                + ", ".join(sorted(missing))
                + ". Retain each question; for a merge use status merged, merged_into, and closure_reason."
            )
        by_id = {q.id: q for q in index.questions}
        for question in index.questions:
            if question.status == "merged":
                target = by_id.get(question.merged_into or "")
                if (
                    target is None
                    or target.id == question.id
                    or target.status == "merged"
                    or not question.closure_reason
                ):
                    raise ToolInputError(
                        "Merged questions require a distinct, existing non-merged target and closure_reason"
                    )
            elif question.merged_into is not None:
                raise ToolInputError("Only merged questions may have merged_into")
            assessments = (
                {a.source_id: a for a in previous[question.id].source_assessments}
                if question.id in previous
                else {}
            )
            submitted: dict[str, bool] = {}
            for assessment in question.source_assessments:
                if assessment.source_id not in sources:
                    raise ToolInputError(
                        f"Source {assessment.source_id} is not saved evidence"
                    )
                if (
                    assessment.source_id in submitted
                    and submitted[assessment.source_id] != assessment.useful
                ):
                    raise ToolInputError("Conflicting duplicate source assessments")
                submitted[assessment.source_id] = assessment.useful
                old = assessments.get(assessment.source_id)
                if old and old.useful and not assessment.useful:
                    raise ToolInputError(
                        "Useful evidence cannot be changed into an unproductive reread"
                    )
                if old and not old.useful and assessment.useful:
                    del assessments[assessment.source_id]
                assessments[assessment.source_id] = assessment
            question.source_assessments = list(assessments.values())
            self.sources.validate_citations(question.answer or "")
            if question.status == "answered" and (
                not question.answer or not question.answer_basis
            ):
                raise ToolInputError(
                    "Answered questions require an answer and answer_basis"
                )
            if question.status == "needs_interview" and not question.closure_reason:
                raise ToolInputError(
                    "Deferred questions require a closure reason, including exhausted public leads when fewer than three unproductive pages"
                )
            if finishing and question.status == "open":
                raise ToolInputError("Cannot finish with open questions")
        return index

    def update_questions(self, index: QuestionIndex) -> dict[str, JsonValue]:
        saved = self.validate_questions(index)
        save_json(self.directory, "questions.json", saved.model_dump(mode="json"))
        return {
            "index": saved.model_dump(mode="json"),
            "progress": {q.id: q.unproductive_pages for q in saved.questions},
        }

    def validate_profile(self, content: str) -> None:
        if not content.strip():
            raise ToolInputError("Profile must contain nonempty Markdown")
        if self.sources.stage == "orientation":
            if not self.sources.pages_read():
                raise ToolInputError(
                    "Read both starting pages before writing the profile"
                )
            for url in self.sources.inputs.urls:
                if not any(
                    value == url and f"[{key}]" in content
                    for key, value in self.sources.source_index().items()
                ):
                    raise ToolInputError(
                        "Profile must reference every starting source using its short source ID"
                    )
        self.sources.validate_citations(content)

    def update_profile(self, content: str) -> dict[str, JsonValue]:
        self.validate_profile(content)
        write_text(self.directory, "profile.md", content)
        return {"artifact": "profile.md", "saved": True}

    def finish_research(
        self, reason: str, profile: str, question_index: QuestionIndex
    ) -> dict[str, JsonValue]:
        if self.sources.stage != "research":
            raise ToolInputError("Research is not active")
        if not reason.strip() or not profile.strip():
            raise ToolInputError("Provide a nonempty profile and completion reason")
        self.sources.validate_artifacts()
        self.sources.validate_citations(profile)
        index = self.validate_questions(question_index, finishing=True)
        write_text(self.directory, "profile.md", profile)
        save_json(self.directory, "questions.json", index.model_dump(mode="json"))
        save_json(self.directory, "research/completion.json", {"reason": reason})
        return {"artifact": "research/completion.json", "finished": True}
