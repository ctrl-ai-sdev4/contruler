"""P1 acceptance tests against the repository Hermes renderer, without starting a CLI.

Original AST definitions are compiled unchanged, including the actual wrapping,
panel, callback, selection and view helpers. Terminal dimensions, English chrome,
CLI bootstrap and input are supplied by this harness. prompt_toolkit's actual
Window and Renderer paint to DummyOutput. No truncation algorithm is copied.
This is an in-memory layout/selection test, not a live terminal E2E test.

Missing information with once available must never be reported as a pass.
"""
import ast
from contextlib import nullcontext
import functools
import importlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import string
import sys
import threading
import time
import textwrap
from types import MethodType, ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from prompt_toolkit.application import Application
from prompt_toolkit.application.current import set_app
from prompt_toolkit.data_structures import Size
from prompt_toolkit.filters import Condition
from prompt_toolkit.input import DummyInput
from prompt_toolkit.layout import ConditionalContainer, FormattedTextControl, HSplit, Layout, Window
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.utils import get_cwidth

REPO = Path(__file__).resolve().parents[2]
HERMES = REPO / 'Hermes_0.22.2/hermes-agent'
sys.path.insert(0, str(HERMES))
sys.path.insert(0, str(REPO / 'adapter/hermes_plugin'))
allow = importlib.import_module('ctrlai_adapter.allow_hook')


def load_definitions(path, namespace, *, functions=(), constants=(), methods=()):
    """Use the exact repository definitions; never import/bootstrap Hermes."""
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    nodes, found = [], set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in functions:
            nodes.append(node)
            found.add(node.name)
        elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in constants for target in node.targets):
            nodes.append(node)
            found.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, ast.FunctionDef) and (node.name, method.name) in methods:
                    nodes.append(method)
                    found.add((node.name, method.name))
    required = set(functions) | set(constants) | set(methods)
    if not required <= found:
        raise AssertionError(f'Hermes renderer interface changed: {required - found}')
    future = ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)
    selected = ast.fix_missing_locations(ast.Module(body=[future, *nodes], type_ignores=[]))
    exec(compile(selected, str(path), 'exec', dont_inherit=True), namespace)


class Renderer:
    def __init__(self):
        # The actual English labels, read from the repository, not invented long
        # translation keys which would change the real renderer's row budget.
        labels = {}
        for line in (HERMES / 'locales/en.yaml').read_text(encoding='utf-8').splitlines():
            match = re.fullmatch(r'    (approval_[a-z_]+): (".*")', line)
            if match:
                labels[match[1]] = json.loads(match[2])

        def translate(key, **values):
            return labels.get(key.removeprefix('cli.tui.'), key).format(**values)

        self.ns = dict(functools=functools, shutil=shutil, textwrap=textwrap, t=translate, time=time, string=string,
                       queue=queue, _time=time, _TIMED_OUT=object(), _approval_outcome_label=str,
                       Window=Window, FormattedTextControl=FormattedTextControl,
                       ConditionalContainer=ConditionalContainer, Condition=Condition)
        load_definitions(HERMES / 'hermes_cli/cli_render.py', self.ns,
                         functions=('_panel_box_width', '_wrap_panel_text', '_wrap_panel_cell_text', '_append_panel_line',
                                    '_append_blank_panel_line'), constants=('_wrap_panel_text_keep_ws',))
        load_definitions(HERMES / 'hermes_cli/cli_tui_mixin.py', self.ns,
                         functions=('_Panel', '_wrap_rows', '_approval_choice_label', '_num_prefix', '_term_rows',
                                    '_approval_screen_matches'),
                         constants=('_PANEL_RESERVED_BELOW', '_APPROVAL_CHOICE_KEYS', '_TYPING_CHARS'),
                         methods=(('CLITuiMixin', '_get_approval_display_fragments'),
                                  ('CLITuiMixin', '_approval_current_page_is_complete'),
                                  ('CLITuiMixin', '_approval_display_is_complete'),
                                  ('CLITuiMixin', '_tui_bind_overlay_navigation'),
                                  ('CLITuiMixin', '_tui_make_approval_number_handler'),
                                  ('CLITuiMixin', '_tui_approval_up'),
                                  ('CLITuiMixin', '_tui_approval_down'),
                                  ('CLITuiMixin', '_tui_enter_overlay'),
                                  ('CLITuiMixin', '_tui_handle_ctrl_c'),
                                  ('CLITuiMixin', '_tui_cancel_voice_recording'),
                                  ('CLITuiMixin', '_tui_cancel_foreground_ui'),
                                  ('CLITuiMixin', '_tui_clear_blocking_overlays'),
                                  ('CLITuiMixin', '_tui_overlay_widget')))
        load_definitions(HERMES / 'hermes_cli/cli_modal_mixin.py', self.ns,
                         functions=('_approval_deadline_is_open',),
                         methods=(('CLIModalMixin', '_approval_callback'),
                                  ('CLIModalMixin', '_approval_choices'),
                                  ('CLIModalMixin', '_clear_active_overlays_for_interrupt'),
                                  ('CLIModalMixin', '_handle_approval_selection')))
        self.cli = ModuleType('cli')
        for name in ('_panel_box_width', '_wrap_panel_text_keep_ws', '_append_panel_line',
                     '_append_blank_panel_line'):
            setattr(self.cli, name, self.ns[name])
        self.cli.CLI_CONFIG, self.cli._DIM, self.cli._RST = {}, '', ''
        self.cli._cprint = lambda *_: None

    def decide(self, command, description, *, choice='once', sizes=((100, 24),), view=False,
               selection_size=None, viewport_rows=None, missing_receipt=False, obscure=False,
               overflow=False, inspection_error=False, mutate=None, inspect=None, page_index=0,
               footer_rows=6, root_type=HSplit, interact=None, **flags):
        """Run Hermes' callback/selection and native painting with memory-only input/output."""
        class Output(DummyOutput):
            size = Size(rows=sizes[0][1], columns=sizes[0][0])

            def get_size(self):
                return self.size

        owner = SimpleNamespace(_approval_state=None, _approval_lock=threading.Lock(),
                                _invalidate=lambda: None, _ring_bell=lambda **_: None,
                                _persist_prompt_summary=lambda *_: None)
        for name in ('_approval_callback', '_approval_choices', '_handle_approval_selection',
                     '_get_approval_display_fragments', '_approval_current_page_is_complete',
                     '_approval_display_is_complete', '_tui_overlay_widget'):
            setattr(owner, name, MethodType(self.ns[name], owner))
        if overflow:
            render = owner._get_approval_display_fragments

            def overflowing_fragments():
                # Fault injection: source and screen agree, but content crosses the panel border.
                return [(style, text + '한' * 8 if style == 'class:approval-desc' else text)
                        for style, text in render()]

            owner._get_approval_display_fragments = overflowing_fragments
        widget = owner._tui_overlay_widget(owner._get_approval_display_fragments, '_approval_state')
        owner._app = Application(layout=Layout(root_type([widget, Window(height=footer_rows)])),
                                 input=DummyInput(), output=Output())
        frames = []

        def paint(columns, rows):
            owner._app.output.size = Size(rows=rows, columns=columns)
            with patch.object(shutil, 'get_terminal_size', return_value=os.terminal_size((columns, rows))), set_app(owner._app):
                owner._app.render_counter += 1
                owner._app.renderer.render(owner._app, owner._app.layout)
                if viewport_rows is not None:
                    from prompt_toolkit.layout.screen import Screen, WritePosition
                    from prompt_toolkit.layout.mouse_handlers import MouseHandlers
                    screen = Screen()
                    owner._approval_window.write_to_screen(
                        screen, MouseHandlers(), WritePosition(0, 0, columns, viewport_rows), '', True, None)
                    owner._app.renderer._last_screen = screen
                fragments = owner._get_approval_display_fragments()
            frames.append(dict(
                content=''.join(text.strip() for style, text in fragments
                                if style in ('class:approval-desc', 'class:approval-cmd')),
                panel=''.join(text for _style, text in fragments),
                page_frame=owner._approval_state.get('approval_page_frame'),
                choices=list(owner._approval_state['choices']),
                available=max(0, rows - self.ns['_PANEL_RESERVED_BELOW'])))

        def paint_now():
            if owner._approval_state:
                if not frames:
                    owner._approval_state['approval_page_index'] = page_index
                paint(*sizes[0])

        def poll(response_queue, _deadline):
            for size in sizes[1:]:
                paint(*size)
            if view and 'view' in owner._approval_state['choices']:
                owner._approval_state['selected'] = owner._approval_state['choices'].index('view')
                owner._handle_approval_selection()
                paint(*sizes[-1])
            columns, rows = selection_size or sizes[-1]
            owner._app.output.size = Size(rows=rows, columns=columns)
            if missing_receipt:
                owner._approval_window.render_info = None
            if inspection_error:
                # The native screen inspection must fail closed on an internal mapping exception.
                del owner._approval_window.render_info._rowcol_to_yx[0, 0]
            if obscure:
                from prompt_toolkit.layout.screen import Char
                info = owner._approval_window.render_info
                row = next(i for i in range(info.ui_content.line_count)
                           if any(part[0] == 'class:approval-desc' for part in info.ui_content.get_line(i)))
                y, x = info._rowcol_to_yx[row, 0]
                owner._app.renderer.last_rendered_screen.data_buffer[y][x + 3] = Char('X')
            if mutate:
                mutate(owner._approval_state)
            owner._approval_state['selected'] = owner._approval_state['choices'].index(choice)
            with patch.object(shutil, 'get_terminal_size', return_value=os.terminal_size((columns, rows))):
                if interact:
                    with set_app(owner._app):
                        outcome = interact(owner, paint)
                    if outcome is self.ns['_TIMED_OUT']:
                        return outcome
                    if not response_queue.empty():
                        return response_queue.get_nowait()
                if inspect:
                    inspect(owner, frames)
                owner._handle_approval_selection()
            return response_queue.get_nowait()

        owner._paint_now, owner._poll_modal_queue = paint_now, poll
        with patch.dict(sys.modules, {'cli': self.cli}):
            result = owner._approval_callback(command, description, **flags)
        return result, frames

    def frame(self, command, description, *, columns=100, rows=24, view=False):
        choices = self.ns['_approval_choices'](None, command, allow_session=False, allow_permanent=False)
        state = dict(command=command, description=description, choices=choices,
                     selected=0, response_queue=queue.Queue())
        owner = SimpleNamespace(_approval_state=state, _invalidate=lambda: None)
        if view and 'view' in choices:
            state['selected'] = choices.index('view')
            self.ns['_handle_approval_selection'](owner)
        with patch.dict(sys.modules, {'cli': self.cli}), patch.object(
                shutil, 'get_terminal_size', return_value=os.terminal_size((columns, rows))):
            fragments = self.ns['_get_approval_display_fragments'](owner)
        # Do not count borders/padding as data. Joining wrapped pieces preserves
        # the source characters; it also detects literal truncation by Hermes.
        content = ''.join(text.strip() for style, text in fragments
                          if style in ('class:approval-desc', 'class:approval-cmd'))
        panel = ''.join(text for _style, text in fragments)
        return dict(content=content, panel=panel, choices=state['choices'],
                    available=max(0, rows - self.ns['_PANEL_RESERVED_BELOW']))


def message():
    return dict(title='POLICY_TITLE', risks=['RISK_A', 'RISK_B'], unchecked=['UNCHECKED_A', 'UNCHECKED_B'])


class EscalateRendererTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.renderer = Renderer()

    def request(self, tool, arguments, policy, *, choice='once', sizes=((100, 24),), mcp_tool=None, **options):
        frames, calls = [], []

        def callback(command, description, **flags):
            calls.append((command, description, flags))
            result, painted = self.renderer.decide(command, description, choice=choice, sizes=sizes,
                                                   **options, **flags)
            frames.extend(painted)
            return result

        wait = ModuleType('tools.approval_human_wait')
        wait.human_wait_window = nullcontext
        with patch.dict(sys.modules, {'tools.approval_human_wait': wait}):
            result, _elapsed = allow._request_user_decision(policy, tool, arguments, callback, mcp_tool=mcp_tool)
        return result, frames, calls

    def assert_visible(self, frame, required):
        missing = [text for text in required if text not in frame['content']]
        self.assertFalse(missing, f'Important text omitted by Hermes renderer: {missing!r}')
        # Embedded newlines alone can overflow the viewport even if the fragment
        # list contains every field. Width wrapping could require MORE rows.
        self.assertLessEqual(len(frame['panel'].splitlines()), frame['available'],
                             'Approval panel cannot fit the source renderer row budget')

    def test_mcp_identity_policy_and_notice_are_distinct_before_once(self):
        identity = dict(origin='mcp', mcp_server_id='mail', tool_name='search')
        policy = dict(title='메일 검색 승인', risks=['외부 전송'], unchecked=['수신자 확인'])
        result, frames, calls = self.request('mcp__mail__search', {'q': '계약'}, policy, mcp_tool=identity)
        self.assertEqual('once', result)
        self.assertIn('CONTRULER 실행 승인 요청', frames[0]['panel'])
        self.assertNotIn('Dangerous Command', frames[0]['panel'])
        self.assert_visible(frames[0], ['MCP 서버:', '"mail"', 'Tool 이름:', '"search"',
                                       '등록명:', 'mcp__mail__search', 'origin="mcp"',
                                       '실행 인자:', '계약', '정책 제목:', '메일 검색 승인',
                                       '위험 [1]:', '외부 전송', '미확인 [1]:', '수신자 확인'])
        command, _, flags = calls[0]
        self.assertIn('Allow once', command)
        self.assertIn('검증 통과 시', command)
        self.assertIn('1회', command)
        self.assertEqual({'allow_session': False, 'allow_permanent': False,
                          'require_complete_display': True, 'approval_title': 'CONTRULER 실행 승인 요청'}, flags)

    def test_mcp_description_preserves_nested_values_duplicates_empty_lists_and_extra_fields(self):
        identity = dict(origin='mcp', mcp_server_id='mail', tool_name='search')
        args = {'query': ' 첫째\n둘째\t"끝" ', 'nested': {'flags': [False, None, 0, '한글']}}
        policy = dict(title=' 제목\n끝 ', risks=[' 위험 ', ' 위험 '], unchecked=[],
                      extra={'unchecked': ['추가 확인'], 'flag': False})
        _, _, calls = self.request('mcp__mail__search', args, policy, mcp_tool=identity)
        lines = calls[0][1].splitlines()
        for label, expected in (('실행 인자:', args), ('정책 제목:', policy['title']),
                                ('위험 [1]:', policy['risks'][0]), ('위험 [2]:', policy['risks'][1]),
                                ('미확인:', []), ('추가 정책 정보:', {'extra': policy['extra']})):
            with self.subTest(label=label):
                line = next(line for line in lines if line.startswith(label))
                self.assertEqual(expected, json.loads(line[len(label):]))
        policy.update(risks=[], unchecked=[' 확인 ', ' 확인 '])
        _, _, calls = self.request('mcp__mail__search', {}, policy, mcp_tool=identity)
        self.assertIn('위험: []', calls[0][1])
        for index in (1, 2):
            self.assertIn(f'미확인 [{index}]: " 확인 "', calls[0][1])

    def test_mcp_incomplete_display_never_allows_once_and_deny_stays_explicit(self):
        identity = dict(origin='mcp', mcp_server_id='mail', tool_name='search')
        policy = dict(title='승인', risks=['위험'], unchecked=[])
        for args, changed_policy, options in (
                ({'q': 'x' * 1600 + 'ARG_END'}, policy, {}),
                ({}, {**policy, 'extra': 'x' * 1600 + 'EXTRA_END'}, {}),
                ({}, {**policy, 'unchecked': [f'확인 {n}' for n in range(20)]}, {}),
                ({}, policy, {'sizes': ((32, 12),)}),
                ({}, policy, {'sizes': ((100, 40), (32, 12))}),
                ({}, policy, {'missing_receipt': True}),
                ({}, policy, {'obscure': True}),
                ({}, policy, {'mutate': lambda state: state.update(title='CHANGED')})):
            with self.subTest(args=args, options=options):
                result, _, _ = self.request('mcp__mail__search', args, changed_policy,
                                            mcp_tool=identity, **options)
                self.assertEqual('display_incomplete', result)
        result, _, _ = self.request('mcp__mail__search', {'q': 'x' * 1600}, policy,
                                    mcp_tool=identity, choice='deny')
        self.assertEqual('deny', result)

    def test_native_title_is_preserved_with_and_without_display_gate(self):
        for flags in ({}, {'require_complete_display': True}):
            result, frames = self.renderer.decide('pwd', 'policy', **flags)
            self.assertEqual('once', result)
            self.assertIn('Dangerous Command', frames[0]['panel'])

    def test_common_ui_covers_builtins_without_inferring_identity_from_arguments(self):
        policy = dict(title='작업 승인', risks=['위험'], unchecked=['확인 전'])
        for tool in ('terminal', 'read_file', 'registered_extra_builtin'):
            with self.subTest(tool=tool):
                args = {'origin': 'mcp', 'mcp_server_id': 'forged', 'tool_name': 'forged'}
                result, frames, calls = self.request(tool, args, policy, sizes=((100, 40),))
                self.assertEqual('once', result)
                self.assertIn('CONTRULER 실행 승인 요청', frames[0]['panel'])
                self.assert_visible(frames[0], ['Tool 유형: 내장 (origin="built_in")',
                                               'Tool 이름:', tool, '실행 인자:', 'forged',
                                               '정책 제목:', '작업 승인', '위험 [1]:', '미확인 [1]:'])
                fields = dict(line.split(': ', 1) for line in calls[0][1].splitlines())
                self.assertEqual(tool, json.loads(fields['Tool 이름']))
                self.assertEqual(args, json.loads(fields['실행 인자']))
                self.assertNotIn('MCP 서버', fields)
                self.assertEqual({'allow_session': False, 'allow_permanent': False,
                                  'require_complete_display': True,
                                  'approval_title': 'CONTRULER 실행 승인 요청'}, calls[0][2])

    def test_terminal_short_request_all_required_information_visible_before_once(self):
        result, frames, _calls = self.request('terminal', {'command': 'pwd'}, message())
        self.assertEqual('once', result)
        self.assert_visible(frames[0], ['terminal', 'pwd', 'POLICY_TITLE', 'RISK_A', 'RISK_B',
                                        'UNCHECKED_A', 'UNCHECKED_B'])

    def test_read_file_short_request_all_required_information_visible_before_once(self):
        result, frames, _calls = self.request('read_file', {'path': '/trial/note.txt', 'limit': 2}, message())
        self.assertEqual('once', result)
        self.assert_visible(frames[0], ['read_file', '/trial/note.txt', 'limit', '2', 'POLICY_TITLE',
                                        'RISK_A', 'RISK_B', 'UNCHECKED_A', 'UNCHECKED_B'])

    def test_long_arguments_are_visible_or_once_is_refused(self):
        result, frames, _calls = self.request('terminal', {'command': 'x' * 1600 + 'ARGUMENT_END'}, message())
        self.assertEqual('display_incomplete', result)
        if result == 'once':
            self.assert_visible(frames[0], ['ARGUMENT_END', 'POLICY_TITLE', 'RISK_A', 'UNCHECKED_B'])

    def test_long_policy_is_visible_or_once_is_refused(self):
        policy = message()
        policy['risks'].append('risk ' * 400 + 'FINAL_RISK')
        result, frames, _calls = self.request('terminal', {'command': 'pwd'}, policy)
        self.assertEqual('display_incomplete', result)
        if result == 'once':
            self.assert_visible(frames[0], ['pwd', 'POLICY_TITLE', 'FINAL_RISK', 'UNCHECKED_B'])

    def test_multiple_risks_and_unchecked_are_visible_or_once_is_refused(self):
        policy = dict(title='POLICY_TITLE', risks=[f'RISK_{n}' for n in range(12)],
                      unchecked=[f'UNCHECKED_{n}' for n in range(12)])
        result, frames, _calls = self.request('read_file', {'path': '/trial/note.txt'}, policy)
        self.assertEqual('display_incomplete', result)
        if result == 'once':
            self.assert_visible(frames[0], [policy['title'], *policy['risks'], *policy['unchecked']])

    def test_korean_special_characters_newlines_are_visible_or_once_is_refused(self):
        policy = dict(title='승인 판단', risks=['외부 전송 위험 ⚠', '첫째\n둘째'],
                      unchecked=['확인 전 항목', '마지막 확인 😀'])
        result, frames, _calls = self.request('read_file', {'path': '/trial/시험 파일.txt'}, policy)
        self.assertEqual('once', result)
        self.assert_visible(frames[0], ['시험 파일.txt', '승인 판단', '외부 전송 위험',
                                        '첫째', '둘째', '마지막 확인'])
        rows = frames[0]['panel'].splitlines()
        self.assertTrue(all(get_cwidth(row) <= get_cwidth(rows[0]) for row in rows))

    def test_narrow_terminal_must_not_accept_once_with_missing_information(self):
        result, frames, _calls = self.request('terminal', {'command': 'pwd'}, message(), sizes=((32, 12),))
        self.assertEqual('display_incomplete', result)
        if result == 'once':
            self.assert_visible(frames[0], ['pwd', 'POLICY_TITLE', 'RISK_A', 'UNCHECKED_B'])

    def test_resize_during_callback_must_not_accept_once_with_missing_information(self):
        result, frames, _calls = self.request('terminal', {'command': 'pwd'}, message(),
                                             sizes=((100, 40), (32, 12)))
        self.assertEqual('display_incomplete', result)
        if result == 'once':
            for frame in frames:
                self.assert_visible(frame, ['pwd', 'POLICY_TITLE', 'RISK_A', 'UNCHECKED_B'])

    def test_view_must_not_be_assumed_to_display_all_of_a_long_command(self):
        command = 'Original Tool: terminal; ' + 'x' * 1600 + 'ARGUMENT_END'
        frame = self.renderer.frame(command, json.dumps(message()), view=True)
        # View still clips native Hermes content: require the actual selection to refuse it.
        self.assertNotIn('ARGUMENT_END', frame['content'])
        result, painted = self.renderer.decide(command, json.dumps(message()), view=True,
                                               require_complete_display=True)
        self.assertEqual('display_incomplete', result)
        if result == 'once':
            self.assert_visible(painted[-1], ['ARGUMENT_END', 'POLICY_TITLE', 'RISK_A', 'UNCHECKED_B'])

    def test_deny_input_and_once_only_flags_are_preserved(self):
        result, _frames, calls = self.request('terminal', {'command': 'pwd'}, message(), choice='deny')
        self.assertEqual('deny', result)
        self.assertEqual({'allow_session': False, 'allow_permanent': False,
                          'require_complete_display': True, 'approval_title': 'CONTRULER 실행 승인 요청'}, calls[0][2])

    def test_resize_without_repaint_is_checked_at_selection(self):
        for size in ((32, 12), (120, 40)):
            with self.subTest(size=size):
                result, _, _ = self.request('terminal', {'command': 'pwd'}, message(), selection_size=size)
                self.assertEqual('display_incomplete', result)

    def test_restored_size_allows_once_only_after_complete_repaint(self):
        result, frames, _ = self.request('terminal', {'command': 'pwd'}, message(),
                                         sizes=((100, 40), (32, 12), (100, 40)))
        self.assertEqual('once', result)
        self.assert_visible(frames[-1], ['pwd', 'POLICY_TITLE', 'RISK_A', 'UNCHECKED_B'])

    def test_short_view_can_allow_once_after_complete_repaint(self):
        command = 'Tool: read_file /trial/' + 'a' * 55
        result, frames = self.renderer.decide(command, json.dumps(message()), view=True,
                                              require_complete_display=True)
        self.assertIn('view', frames[0]['choices'])
        self.assertNotIn('view', frames[-1]['choices'])
        self.assertEqual('once', result)

    def test_view_does_not_bypass_long_policy_or_new_terminal_size(self):
        command = 'Tool: read_file /trial/' + 'a' * 55
        for description, size in (('policy ' * 400, None), (json.dumps(message()), (32, 12))):
            with self.subTest(long_policy=size is None):
                result, frames = self.renderer.decide(command, description, view=True, selection_size=size,
                                                      require_complete_display=True)
                self.assertIn('view', frames[0]['choices'])
                self.assertEqual('display_incomplete', result)

    def test_missing_or_clipped_actual_window_and_changed_content_fail_closed(self):
        for options in (dict(missing_receipt=True), dict(viewport_rows=4), dict(obscure=True),
                        dict(overflow=True), dict(inspection_error=True),
                        dict(mutate=lambda state: state.update(description='CHANGED'))):
            with self.subTest(options=options):
                result, _, _ = self.request('terminal', {'command': 'pwd'}, message(), **options)
                self.assertEqual('display_incomplete', result)

    def test_cell_wrapping_preserves_unicode_spaces_and_explicit_blank_rows(self):
        wrap = self.renderer.ns['_wrap_panel_text']
        for text in ('  한글 시험  끝 ', '漢字😀e\u0301⚠️한글abc', '한' * 20):
            with self.subTest(text=text):
                rows = wrap(text, 8, keep_ws=True, cell_width=True)
                self.assertEqual(text, ''.join(rows))
                self.assertTrue(all(get_cwidth(row) <= 8 for row in rows))
        self.assertEqual(['첫째', '', '둘째'], wrap('첫째\n\n둘째', 8, keep_ws=True, cell_width=True))
        rows = wrap('한글' * 8, 8, subsequent_indent='  ', keep_ws=True, cell_width=True)
        self.assertEqual('한글' * 8, rows[0] + ''.join(row[2:] for row in rows[1:]))
        self.assertTrue(all(get_cwidth(row) <= 8 for row in rows))

    def test_cell_padding_and_box_width_use_terminal_cells(self):
        append = self.renderer.ns['_append_panel_line']
        fragments = []
        append(fragments, 'border', 'content', '한😀e\u0301', 20, cell_width=True)
        self.assertEqual(22, get_cwidth(''.join(text for _, text in fragments).rstrip('\n')))
        self.assertIn('한😀e\u0301', ''.join(text for _, text in fragments))
        with patch.object(shutil, 'get_terminal_size', return_value=os.terminal_size((100, 24))):
            self.assertEqual(66, self.renderer.ns['_panel_box_width']('', ['한' * 30], cell_width=True))

    def test_short_unicode_requests_pass_native_screen_and_selection_checks(self):
        for value in ('한글 漢字', '😀 ⚠️', 'cafe\u0301'):
            with self.subTest(value=value):
                result, frames, _ = self.request('read_file', {'path': '/trial/' + value},
                                                 dict(title=value, risks=[], unchecked=[]))
                self.assertEqual('once', result)
                rows = frames[-1]['panel'].splitlines()
                self.assertTrue(all(get_cwidth(row) == get_cwidth(rows[0]) for row in rows))

    def test_unicode_format_characters_still_fail_closed(self):
        result, _, _ = self.request('terminal', {'command': 'pwd'},
                                     dict(title='zero\u200dwidth', risks=[], unchecked=[]))
        self.assertEqual('display_incomplete', result)

    def test_shared_helpers_keep_legacy_defaults(self):
        wrap = self.renderer.ns['_wrap_panel_text']
        for text in ('a b ' * 8, '한글 시험' * 4, '첫째\n\n둘째'):
            with self.subTest(text=text):
                self.assertEqual(textwrap.wrap(text, width=8, replace_whitespace=False,
                                               drop_whitespace=False) or [''], wrap(text, 8, keep_ws=True))
        fragments = []
        self.renderer.ns['_append_panel_line'](fragments, 'border', 'content', '한글', 20)
        self.assertEqual('│ ' + '한글'.ljust(18) + ' │\n', ''.join(text for _, text in fragments))

    def test_native_approvals_keep_default_without_opt_in(self):
        result, _ = self.renderer.decide('x' * 1600, 'policy ' * 400)
        self.assertEqual('once', result)

    def test_deny_remains_explicit_even_when_display_is_incomplete(self):
        result, _, _ = self.request('terminal', {'command': 'x' * 1600}, message(), choice='deny')
        self.assertEqual('deny', result)

    def test_guard_permit_requires_common_ui_for_each_supported_tool_and_keeps_non_once_outcomes(self):
        control = importlib.import_module('ctrlai_adapter.guard_control')
        registry = importlib.import_module('ctrlai_adapter.hermes_registry')
        wait = ModuleType('tools.approval_human_wait')
        wait.human_wait_window, wait.human_wait_ceiling = nullcontext, lambda: 300
        identity = SimpleNamespace(original_tool_name='search', server_name='mail')
        policy = dict(title='승인', risks=['위험'], unchecked=[])
        targets = (
            ('terminal', dict(origin='built_in', tool_name='terminal', agent_id='test-agent')),
            ('read_file', dict(origin='built_in', tool_name='read_file', agent_id='test-agent')),
            ('write_file', dict(origin='built_in', tool_name='write_file', agent_id='test-agent')),
            ('patch', dict(origin='built_in', tool_name='patch', agent_id='test-agent')),
            ('mcp__mail__search', dict(origin='mcp', tool_name='search', mcp_server_id='mail')))
        for name, tool in targets:
            for choice, args, size, expected, permits in (
                    ('once', {'q': '계약'}, None, (None, 'once'), 1),
                    ('once', {'q': 'x' * 1600}, None, (control.CONTROL_APPROVAL_FAILED, 'failed'), 0),
                    ('once', {}, (32, 12), (control.CONTROL_APPROVAL_FAILED, 'failed'), 0),
                    ('deny', {}, None, (control.CONTROL_USER_DENIED, 'deny'), 0),
                    ('cancelled', {}, None, (control.CONTROL_APPROVAL_FAILED, 'failed'), 0),
                    ('legacy_callback', {}, None, (control.CONTROL_APPROVAL_FAILED, 'failed'), 0)):
                with self.subTest(tool=name, choice=choice, size=size):
                    record = SimpleNamespace(session_id='session', call_id='call', control_message=policy,
                                             payload=json.dumps({'tool': tool, 'arguments': args}))
                    links, gate = Mock(), object()

                    def callback(command, description, **flags):
                        links.permitted.assert_not_called()
                        self.assertEqual('CONTRULER 실행 승인 요청', flags['approval_title'])
                        self.assertTrue(flags['require_complete_display'])
                        fields = dict(line.split(': ', 1) for line in description.splitlines())
                        self.assertEqual(tool['tool_name'], json.loads(fields['Tool 이름']))
                        self.assertEqual(args, json.loads(fields['실행 인자']))
                        if tool['origin'] == 'mcp':
                            self.assertEqual(tool['mcp_server_id'], json.loads(fields['MCP 서버']))
                        else:
                            self.assertEqual('내장 (origin="built_in")', fields['Tool 유형'])
                        if choice == 'cancelled':
                            return 'cancelled'
                        return self.renderer.decide(command, description, choice=choice,
                                                    selection_size=size, **flags)[0]

                    if choice == 'legacy_callback':
                        def callback(command, description, *, allow_session, allow_permanent,
                                     require_complete_display):
                            self.fail('An incompatible Host must fail before approval input')

                    with patch.dict(sys.modules, {'tools.approval_human_wait': wait}), \
                            patch.object(allow, '_current_classic_cli_callback', return_value=callback), \
                            patch.object(registry, 'mcp_approval_target', return_value=(identity,)), \
                            patch.object(control, '_classic_approval_gate', return_value=gate):
                        result = control._request_guard_user_decision(
                            name, args, record, object(), links, 10, lambda: 0,
                            SimpleNamespace(builtin=('test-agent', None), builtin_target=lambda n:
                                            (SimpleNamespace(tool_name=n),)), object())
                    self.assertEqual(expected, result)
                    self.assertEqual(permits, links.permitted.call_count)

    def test_common_ui_requires_a_verified_configured_guard_target(self):
        control = importlib.import_module('ctrlai_adapter.guard_control')
        registry = importlib.import_module('ctrlai_adapter.hermes_registry')
        for tool in ('write_file', 'plugin_tool', 'mcp__unverified__search'):
            with self.subTest(tool=tool):
                callback, links = Mock(return_value='once'), Mock()
                record = SimpleNamespace(session_id='session', call_id='call', payload='{}')
                with patch.object(allow, '_current_classic_cli_callback', return_value=callback), \
                        patch.object(registry, 'mcp_approval_target', return_value=None):
                    result = control._request_guard_user_decision(
                        tool, {}, record, object(), links, 10, lambda: 0,
                        SimpleNamespace(builtin=None, builtin_target=lambda n: None), object())
                self.assertEqual((control.CONTROL_APPROVAL_FAILED, None), result)
                callback.assert_not_called()
                links.permitted.assert_not_called()

    def test_guard_permit_requires_complete_native_selection_and_distinguishes_deny(self):
        control = importlib.import_module('ctrlai_adapter.guard_control')
        wait = ModuleType('tools.approval_human_wait')
        wait.human_wait_window, wait.human_wait_ceiling = nullcontext, lambda: 300
        cases = (
            ('once', 'pwd', None, (None, 'once'), 1),
            ('once', 'x' * 1600, None, (control.CONTROL_APPROVAL_FAILED, 'failed'), 0),
            ('once', 'pwd', (32, 12), (control.CONTROL_APPROVAL_FAILED, 'failed'), 0),
            ('deny', 'x' * 1600, None, (control.CONTROL_USER_DENIED, 'deny'), 0),
        )
        for choice, command, selection_size, expected, permits in cases:
            with self.subTest(choice=choice, long=len(command) > 3, selection_size=selection_size):
                args = {'command': command}
                record = SimpleNamespace(session_id='session', call_id='call', control_message=message(),
                                         payload=json.dumps({'tool': {'origin': 'built_in', 'tool_name': 'terminal',
                                                                   'agent_id': 'test-agent'}, 'arguments': args}))
                links, gate = Mock(), object()

                def callback(command, description, **flags):
                    links.permitted.assert_not_called()
                    return self.renderer.decide(command, description, choice=choice,
                                                selection_size=selection_size, **flags)[0]

                with patch.dict(sys.modules, {'tools.approval_human_wait': wait}), \
                        patch.object(allow, '_current_classic_cli_callback', return_value=callback), \
                        patch.object(control, '_classic_approval_gate', return_value=gate):
                    result = control._request_guard_user_decision(
                        'terminal', args, record, object(), links, 10, lambda: 0,
                        SimpleNamespace(builtin=('test-agent', None), builtin_target=lambda n:
                                        (SimpleNamespace(tool_name=n),)), object())
                self.assertEqual(expected, result)
                self.assertEqual(permits, links.permitted.call_count)


class EscalateWrappedDispatchTests(unittest.TestCase):
    """UI-dependent dispatch coverage, separate from the stdlib-only Wrapped suite."""

    @classmethod
    def setUpClass(cls):
        from test_allow_hermes_dispatch import WrappedHermesDispatchTests
        cls.dispatch_test_class = WrappedHermesDispatchTests
        # Renderer.decide patches sys.modules for the CLI facade, so imports made
        # inside it are rolled back. Load real third-party UI dependencies here.
        importlib.import_module('rich.console')
        importlib.import_module('rich.text')
        cls.native_renderer = Renderer()
        # Warm lazy UI imports before the dispatch fixture installs its unchanged import guard.
        cls.native_renderer.decide('bootstrap', 'short', require_complete_display=True)

    def setUp(self):
        # Reuse fixture setup on this TestCase so its cleanups and failures belong to this test.
        import test_allow_hermes_dispatch as dispatch_fixture
        # Load the page renderer and its exact transitive source dependencies via
        # the fixture's SourceOnlyLoader/allowlist. Do not restore cleared modules
        # or bypass the fixture's import, I/O, process or Handler assertions.
        page_sources = (
            'hermes_cli.cli_approval_page_display', 'hermes_cli.cli_approval_pages',
            'hermes_cli.cli_approval_page_review',
            'hermes_cli.cli_render', 'agent.think_scrubber', 'hermes_cli.banner',
            'hermes_cli.source_check', 'hermes_cli.source_releases', 'hermes_cli.release_channels',
            'hermes_cli.steward', 'hermes_cli.update_channel', 'hermes_cli.version_info',
            'pm.environments', 'pm.paths')
        self.dispatch_test_class.setUp(self)
        finder = next(item for item in sys.meta_path if isinstance(item, dispatch_fixture.SourceAllowlist))
        finder.sources.update({name: HERMES.joinpath(*name.split('.')).with_suffix('.py')
                               for name in page_sources})
        finder.sources['pm'] = HERMES / 'pm/__init__.py'
        # The isolated package double needs the release metadata imported by the
        # real banner helper; this adds no module or import permission.
        sys.modules['hermes_cli'].__release_date__ = 'synthetic-test-release'

    def tearDown(self):
        self.dispatch_test_class.tearDown(self)

    def test_native_display_gate_controls_wrapped_terminal_and_read_file_dispatch(self):
        renderer = self.native_renderer
        for tool in ('terminal', 'read_file'):
            for choice, long, selection_size, count in (
                    ('once', False, None, 1), ('deny', False, None, 0),
                    ('once', True, None, 0), ('once', False, (32, 12), 0)):
                with self.subTest(tool=tool, choice=choice, long=long, selection_size=selection_size):
                    self.calls.clear()
                    self.read_calls.clear()
                    args = ({'command': 'x' * 1600 if long else 'pwd'} if tool == 'terminal' else
                            {'path': '/' + 'x' * 1600 if long else '/trial/note.txt', 'limit': 2})
                    callback_errors = []

                    def callback(command, description, **flags):
                        try:
                            return renderer.decide(command, description, choice=choice,
                                                   selection_size=selection_size, **flags)[0]
                        except Exception as error:
                            callback_errors.append(error)
                            return 'display_incomplete'

                    self.callback.side_effect = callback
                    result = self.dispatch_test_class.invoke(self, tool_name=tool, arguments=args)
                    if callback_errors:
                        raise callback_errors[0]
                    self.assertEqual(count, len(self.calls) + len(self.read_calls))
                    self.assertEqual(count == 0, 'error' in result)
                    self.dispatch_test_class.assert_restored(self)


if __name__ == '__main__':
    unittest.main()
