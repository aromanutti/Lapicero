"""Ask Claude from the window: questions, their running Claude Code calls, and saved chats."""

import json
from uuid import uuid4

from PySide6.QtCore import QDateTime, QPoint, QRectF
from PySide6.QtWidgets import QMenu

from . import theme
from .ask import (MCP_CONFIG_FILE, REVIEW_QUESTION, ClaudeAsk, build_message, build_prompt, build_review_prompt,
                  build_text_prompt, mcp_config)
from .chats import ChatStore, chat_title, new_chat as new_chat_record
from .i18n import tr


class AskController:
    """Runs the window's Ask Claude conversations; the window owns the panel and prompt widgets."""

    def __init__(self, window, chats_dir):
        self.window = window
        self.asks = {}  # ask id -> running ClaudeAsk
        self._ask_records = {}  # ask id -> chat it was asked in, until it is answered
        self._session_id = None  # Claude Code session of the current conversation, once known
        self.chat_record = None  # Saved chat shown in the panel; created by its first question
        self.chat_store = ChatStore(chats_dir)
        self._prompt_region = None

    def ask_about(self, region, question=None, review=False):
        """Ask Claude about a document region of the open page; returns the ask id or None."""
        window = self.window
        if window._page_id is None:
            return None
        if review:
            return self._review(region, (question or "").strip())
        if question is None:
            # Typed in a box beside the region, which stays marked; Enter sends it here again.
            self.open_prompt(region)
            return None
        question = question.strip()
        if not question:
            return None
        page = window.library.page(window._page_id)
        ask_id = window.ai.create_ask(page, region, question)
        ask = window.ai.asks[ask_id]
        window.ask_panel.add_question(ask_id, page.name, question, ask["png"])
        message = build_message(build_prompt(ask_id, page.name, question, ask["region"]), ask["png"])
        self._run_ask(ask_id, message)
        return ask_id

    def _review(self, region, context):
        """Check a handwritten solution: Claude circles the first wrong step in red and explains it."""
        window = self.window
        page = window.library.page(window._page_id)
        shown = tr(REVIEW_QUESTION) + (f": {context}" if context else "")
        ask_id = window.ai.create_ask(page, region, shown)
        ask = window.ai.asks[ask_id]
        window.ask_panel.add_question(ask_id, page.name, shown, ask["png"])
        prompt = build_review_prompt(ask_id, page.name, ask["region"], context)
        self._run_ask(ask_id, build_message(prompt, ask["png"]))
        return ask_id

    def review_submitted(self, context):
        region = self._prompt_region
        self.close_prompt()
        if region is not None:
            self.window.ask_about(region, context, review=True)

    def ask_mode(self):
        """Ask tool: mark an area on the page, or type in the chat panel it opens."""
        self.window.canvas.set_mode("ask")
        self.window.ask_panel.show()

    def ask_text(self, question):
        """Ask Claude without a marked area, continuing the current conversation; returns the ask id."""
        window = self.window
        question = question.strip()
        if not question:
            return None
        page = window.library.page(window._page_id) if window._page_id is not None else None
        page_name = page.name if page is not None else None
        ask_id = uuid4().hex[:12]
        window.ask_panel.add_question(ask_id, page_name, question)
        self._run_ask(ask_id, build_message(build_text_prompt(page_name, question)))
        return ask_id

    def new_chat(self):
        """Show an empty conversation; the next question starts a new chat.

        Questions still being answered keep running; their answers land in their own chat.
        """
        self._save_chat()
        self.chat_record = None
        self._session_id = None
        self.window.ask_panel.clear()
        self.window.ask_panel.open_chat()

    def history_menu(self):
        """Menu of the chats started on the open page, newest first; picking one reopens it."""
        menu = QMenu(self.window)
        chats = self.chat_store.for_page(self.window._page_id)
        if not chats:
            empty = menu.addAction(tr("No chats on this page yet"))
            empty.setEnabled(False)
        for chat in chats:
            when = QDateTime.fromSecsSinceEpoch(int(chat.get("updated", 0))).toString("dd/MM/yyyy HH:mm")
            action = menu.addAction(f"{chat_title(chat)}  ·  {when}")
            action.setCheckable(True)
            action.setChecked(self.chat_record is not None and chat["id"] == self.chat_record["id"])
            action.triggered.connect(lambda _checked=False, chat_id=chat["id"]: self.window.open_chat(chat_id))
        return menu

    def show_history(self):
        button = self.window.ask_panel.history_button
        self.window.history_menu().popup(button.mapToGlobal(QPoint(0, button.height())))

    def open_chat(self, chat_id):
        """Show a saved chat; the next question continues its Claude Code session."""
        chat = self.chat_store.chats.get(chat_id)
        if chat is None or (self.chat_record is not None and chat_id == self.chat_record["id"]):
            return
        self._save_chat()
        self.chat_record = chat
        self._session_id = chat.get("session_id")
        self.window.ask_panel.load(chat["entries"], running=set(self.asks))

    def _save_chat(self):
        """Write the panel's conversation to the current chat's file."""
        panel = self.window.ask_panel
        if self.chat_record is None or not panel.entries:
            return
        self.chat_record["entries"] = panel.saved_entries()
        self.chat_record["session_id"] = self._session_id
        self._store_chat(self.chat_record)

    def _store_chat(self, chat):
        try:
            self.chat_store.save(chat)
        except OSError as exc:
            self.window._set_status(tr("Chat not saved"), tr("Could not save the chat: {error}", error=exc),
                                    theme.ERROR)

    def _set_answer(self, ask_id, text, is_error=False, session_id=""):
        """Put an answer in its chat: the panel when that chat is shown, else its saved file."""
        chat = self._ask_records.pop(ask_id, self.chat_record)
        if chat is not None and chat is not self.chat_record:
            for entry in chat["entries"]:
                if entry.get("ask_id") == ask_id:
                    entry["answer"], entry["error"] = text, is_error
            if session_id:
                chat["session_id"] = session_id
            self._store_chat(chat)
            return
        if session_id:
            self._session_id = session_id  # The next question continues from this answer.
        self.window.ask_panel.set_answer(ask_id, text, is_error)
        self._save_chat()

    def _run_ask(self, ask_id, message):
        """Start Claude Code for a question already shown in the panel, resuming the conversation."""
        window = self.window
        if self.chat_record is None:
            self.chat_record = new_chat_record(window._page_id)
        self._ask_records[ask_id] = self.chat_record
        self._save_chat()
        if not window.start_bridge():
            self._set_answer(ask_id, tr("The AI bridge is not running: {error}", error=window.bridge_error), True)
            return
        config_path = window.bridge.info_path.parent / MCP_CONFIG_FILE
        try:
            config_path.write_text(json.dumps(mcp_config(window.bridge.info_path)), encoding="utf-8")
        except OSError as exc:
            self._set_answer(ask_id, tr("Could not write {path}: {error}", path=config_path, error=exc), True)
            return
        run = ClaudeAsk(ask_id, message, config_path, config_path.parent, program=window.claude_program,
                        model=window.ask_model_combo.currentData(), effort=window.ask_effort_combo.currentData(),
                        resume=self._session_id, parent=window)
        run.finished.connect(window._answered)
        self.asks[ask_id] = run
        run.start()

    def answered(self, ask_id, text, is_error, session_id=""):
        run = self.asks.pop(ask_id, None)
        if run is not None:
            run.deleteLater()
        self._set_answer(ask_id, text, is_error, session_id)

    # The prompt typed beside a marked region --------------------------------

    def open_prompt(self, region):
        self._prompt_region = QRectF(region)
        self.window.canvas.set_pending_region(region)
        self.window.ask_prompt.open()
        self.place_prompt()

    def close_prompt(self):
        self._prompt_region = None
        self.window.canvas.set_pending_region(None)
        self.window.ask_prompt.hide()

    def prompt_submitted(self, question):
        region = self._prompt_region
        self.close_prompt()
        if region is not None:
            self.window.ask_about(region, question)

    def place_prompt(self):
        """Beside the region (right, else left, else below), kept inside the page."""
        window = self.window
        if self._prompt_region is None or not window.ask_prompt.isVisible():
            return
        prompt, gap, pad = window.ask_prompt, 14, 8
        prompt.adjustSize()
        canvas = window.canvas
        origin = canvas.mapTo(window.workspace, QPoint(0, 0))
        rect = canvas.to_widget(self._prompt_region).translated(origin.x(), origin.y())
        left_edge, right_edge = origin.x() + pad, origin.x() + canvas.width() - pad
        top_edge = max(origin.y() + pad, window.toolbar.geometry().bottom() + pad)
        bottom_edge = origin.y() + canvas.height() - pad
        x, y = rect.right() + gap, rect.top()
        if x + prompt.width() > right_edge:
            x = rect.left() - gap - prompt.width()
            if x < left_edge:
                x, y = rect.left(), rect.bottom() + gap
        x = max(left_edge, min(x, right_edge - prompt.width()))
        y = max(top_edge, min(y, bottom_edge - prompt.height()))
        prompt.move(round(x), round(y))
        prompt.raise_()
