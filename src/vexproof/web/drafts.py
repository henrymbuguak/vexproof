"""The review pages: the drafts, one draft's evidence, and approving or rejecting it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from vexproof.approvals.store import Draft, Status, open_store
from vexproof.config import Settings
from vexproof.errors import ApprovalError, UnknownDraftError
from vexproof.web.guard import FormTokens, from_own_page, on_this_computer, read_form

Page = Callable[..., HTMLResponse]
Action = Literal["approve", "reject"]


def add_draft_routes(app: FastAPI, settings: Settings, page: Page) -> None:
    tokens = FormTokens()
    path = settings.approvals_path

    def refuse(status: int, heading: str, what: str) -> HTMLResponse:
        return page("not_found.html", status=status, heading=heading, what=what)

    def review(
        request: Request,
        draft: Draft,
        *,
        status: int = 200,
        form: dict[str, str] | None = None,
        errors: dict[str, str] | None = None,
    ) -> HTMLResponse:
        return page(
            "draft.html",
            status=status,
            draft=draft,
            form=form or {},
            errors=errors or {},
            can_decide=on_this_computer(request),
            tokens={a: tokens.issue(draft.id, a) for a in ("approve", "reject")},
        )

    @app.exception_handler(ApprovalError)
    async def unreadable(_: Request, exc: ApprovalError) -> HTMLResponse:
        if isinstance(exc, UnknownDraftError):
            return refuse(404, "That page is not here", "There is no draft with that link.")
        return refuse(503, "Approvals cannot be read", str(exc))

    @app.get("/drafts", response_class=HTMLResponse)
    def drafts_page() -> HTMLResponse:
        drafts: tuple[Draft, ...] = ()
        if path.is_file():  # looking never creates the store
            with open_store(path) as store:
                drafts = store.drafts()
        waiting = [d for d in drafts if d.status is Status.PENDING]
        decided = [d for d in reversed(drafts) if d.status is not Status.PENDING]
        return page("drafts.html", waiting=waiting, decided=decided)

    @app.get("/drafts/{draft_id}", response_class=HTMLResponse)
    def draft_page(request: Request, draft_id: str) -> HTMLResponse:
        if not path.is_file():
            raise UnknownDraftError(draft_id)
        with open_store(path) as store:
            return review(request, store.get(draft_id))

    async def decide(request: Request, draft_id: str, action: Action) -> Response:
        if not on_this_computer(request) or not from_own_page(request):
            return refuse(
                403,
                "That decision did not come from this app",
                "Open the draft at this computer's own address, such as http://127.0.0.1:8000, "
                f"or run vexproof {action} in a terminal.",
            )
        form = await read_form(request)
        if form is None:
            return refuse(413, "That form is too large", "Use a shorter reason, then try again.")
        if not tokens.valid(form.get("token", ""), draft_id, action):
            return refuse(
                403, "That form has expired", "Open the draft again, then decide from there."
            )
        with open_store(path) as store:
            draft = store.get(draft_id)
            errors = _problems(form, draft, action)
            if errors:
                return review(request, draft, status=422, form=form, errors=errors)
            try:
                if action == "approve":
                    store.approve(draft_id, reviewer=form["reviewer"], channel="web")
                else:
                    store.reject(
                        draft_id, reviewer=form["reviewer"], channel="web", reason=form["reason"]
                    )
            except ApprovalError as exc:  # decided somewhere else since the page was opened
                return refuse(409, "This draft was already decided", f"{exc}.")
        return RedirectResponse(f"/drafts/{draft_id}", status_code=303)

    @app.post("/drafts/{draft_id}/approve", response_model=None)
    async def approve(request: Request, draft_id: str) -> Response:
        return await decide(request, draft_id, "approve")

    @app.post("/drafts/{draft_id}/reject", response_model=None)
    async def reject(request: Request, draft_id: str) -> Response:
        return await decide(request, draft_id, "reject")


def _problems(form: dict[str, str], draft: Draft, action: Action) -> dict[str, str]:
    """Field id -> what to fix. The two forms share a page, so their fields have their own ids."""
    errors = {}
    if action == "approve" and form.get("alert") != draft.alert_id:
        errors["alert"] = f"Type the alert ID exactly: {draft.alert_id}"
    if action == "reject" and not form.get("reason"):
        errors["reason"] = "Say why this clear is wrong."
    if not form.get("reviewer"):
        errors[f"{action}-reviewer"] = "Enter your name, for the record."
    return errors
