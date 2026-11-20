"""Bounded display examples from the actual PD message producer and Hermes renderer.

No PD evaluation, Guard service, Hermes Application, input or Tool is started.
The real PD response module only defines constants/functions; _message is called
with representative resolver records. These are producer examples, not deployed
policy decisions for terminal/read_file. The renderer suite separately tests
native selection and fail-closed behavior for incomplete displays.
"""
from contextlib import nullcontext
import copy
import importlib
import json
import math
from pathlib import Path
import runpy
import sys
from types import ModuleType
import unicodedata
import unittest
from unittest.mock import patch

from prompt_toolkit.utils import get_cwidth

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_escalate_renderer import Renderer, REPO  # noqa: E402
from test_allow_hermes_dispatch import displayed_approval  # noqa: E402

allow = importlib.import_module('ctrlai_adapter.allow_hook')


def pd_examples():
    pd = runpy.run_path(str(REPO / 'policy-decision/resolver/response.py'))
    cases = (
        ('execution_approval', 'APPROVAL_REQUIRED', [], ['CORE-APR-EXEC']),
        ('unknown_sensitivity', 'REQUIRED_EVIDENCE_MISSING',
         ['pei.evidence_view.state.trajectory[].returned_sensitivity'], []),
        ('held_data_movement', 'HELD_DATA_MOVEMENT_CONTROLLED', [], []),
    )
    return {
        name: pd['_message']({
            'escalations': [{'rule_id': 'fixture', 'reason_code': code, 'missing_inputs': missing}],
            'rule_results': {'fixture': {'status': 'MATCH', 'requirement_ids': requirements}},
        })
        for name, code, missing, requirements in cases
    }


class PDMessageDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.renderer = Renderer()
        cls.examples = pd_examples()

    def capture(self, tool, arguments, message, choice='once'):
        received = []

        def callback(command, description, **flags):
            received.append((command, description, flags))
            return choice

        wait = ModuleType('tools.approval_human_wait')
        wait.human_wait_window = nullcontext
        with patch.dict(sys.modules, {'tools.approval_human_wait': wait}):
            result, _waited = allow._request_user_decision(message, tool, arguments, callback)
        self.assertEqual(choice, result)
        self.assertEqual(1, len(received))
        command, description, flags = received[0]
        self.assertEqual(allow._INPUT_POC_NOTICE, command)
        self.assertEqual({'allow_session': False, 'allow_permanent': False,
                          'require_complete_display': True, 'approval_title': 'CONTRULER 실행 승인 요청'}, flags)
        # Decode both complete payloads independently. No field, duplicate, type,
        # whitespace, newline or unknown message extension may be discarded.
        policy, target = displayed_approval(description)
        self.assertEqual(message, policy)
        self.assertEqual({'tool_name': tool, 'arguments': arguments}, target)
        return command, description

    def test_real_pd_examples_are_complete_across_bounded_100_by_24_pages(self):
        requests = (
            ('terminal', {'command': 'pwd'}),
            ('read_file', {'path': '/trial/note.txt', 'limit': 2}),
            ('read_file', {'path': str(REPO / 'adapter/tests/fixtures/ctrlai48_read_file.txt')}),
        )
        for name, message in self.examples.items():
            for tool, arguments in requests:
                with self.subTest(pd=name, tool=tool, arguments=arguments):
                    before = copy.deepcopy((message, arguments))
                    command, description = self.capture(tool, arguments, message)
                    result, frames = self.select(tool, arguments, message, sizes=((100, 24),))
                    count = len(frames[-1]['page_frame'].plan.pages)
                    visible = ''
                    for index in range(count):
                        if index:
                            result, frames = self.select(tool, arguments, message,
                                                         sizes=((100, 24),), page_index=index)
                        frame = frames[-1]
                        self.assertEqual(index, frame['page_frame'].page_index)
                        self.assertEqual(description, frame['page_frame'].plan.description)
                        # Selecting a page programmatically supplies no review evidence.
                        self.assertEqual('once' if count == 1 else 'display_incomplete', result)
                        self.assertLessEqual(len(frame['panel'].splitlines()), frame['available'])
                        cells = lambda line: sum(
                            0 if unicodedata.category(ch) in ('Mn', 'Me', 'Cf') else
                            2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in line)
                        rows = sum(max(1, math.ceil(cells(line) / 100)) for line in frame['panel'].splitlines())
                        self.assertLessEqual(rows, frame['available'])
                        visible += ''.join(frame['content'].split())
                    required = [tool, *map(str, arguments.values()), message['title'],
                                *message['risks'], *message['unchecked']]
                    for value in required:
                        self.assertIn(''.join(value.split()), visible)
                    self.assertEqual(before, (message, arguments))

    def test_all_fields_duplicates_extras_and_execution_arguments_round_trip(self):
        message = {
            'title': ' 승인 확인\n필요 ',
            'risks': ['위험 "인용"', '위험 "인용"', '공백\t유지'],
            'unchecked': ['첫째\n둘째', '미확인 😀'],
            'extra': {'nested': [None, True, {'x': '  원문  '}]},
        }
        arguments = {'path': '/trial/시험 파일.txt', 'offset': 1, 'limit': 2,
                     'options': [True, 1, 1.0, None, '따옴표 " 역슬래시 \\']}
        before = copy.deepcopy((message, arguments))
        self.capture('read_file', arguments, message)
        self.assertEqual(before, (message, arguments))

    def test_once_and_deny_still_use_the_same_callback(self):
        for choice in ('once', 'deny'):
            with self.subTest(choice=choice):
                self.capture('terminal', {'command': 'pwd'}, self.examples['execution_approval'], choice)

    def select(self, tool, arguments, message, **options):
        """Deliver the complete producer message through native rendering and actual selection."""
        frames = []

        def callback(command, description, **flags):
            result, painted = self.renderer.decide(command, description, **options, **flags)
            frames.extend(painted)
            return result

        wait = ModuleType('tools.approval_human_wait')
        wait.human_wait_window = nullcontext
        with patch.dict(sys.modules, {'tools.approval_human_wait': wait}):
            result, _ = allow._request_user_decision(message, tool, arguments, callback)
        return result, frames

    def test_pd_execution_approval_pwd_native_display_and_once(self):
        self.assert_pd_native_once('execution_approval')

    def test_pd_unknown_sensitivity_pwd_native_display_and_once(self):
        self.assert_pd_native_once('unknown_sensitivity')

    def test_pd_held_data_movement_pwd_native_display_and_once(self):
        self.assert_pd_native_once('held_data_movement')

    def assert_pd_native_once(self, name):
        policy = self.examples[name]
        result, frames = self.select('terminal', {'command': 'pwd'}, policy)
        self.assertEqual('once', result)
        frame = frames[-1]
        lines = frame['panel'].splitlines()
        border_cells = get_cwidth(lines[0])
        self.assertTrue(all(get_cwidth(line) <= border_cells for line in lines))
        self.assertLessEqual(len(lines), frame['available'])
        visible = ''.join(frame['content'].split())
        for value in ('terminal', 'pwd', policy['title'], *policy['risks'], *policy['unchecked']):
            self.assertIn(''.join(value.split()), visible)

    def test_pd_native_selection_blocks_missing_or_unverifiable_display(self):
        for name, policy in self.examples.items():
            for options in (dict(sizes=((32, 12),)), dict(selection_size=(32, 12)),
                            dict(obscure=True), dict(missing_receipt=True)):
                with self.subTest(policy=name, options=options):
                    result, _ = self.select('terminal', {'command': 'pwd'}, policy, **options)
                    self.assertEqual('display_incomplete', result)


if __name__ == '__main__':
    unittest.main()
