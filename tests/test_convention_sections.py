"""Stage 4.4: imported convention files are split into sections and only the relevant ones go into a question's prompt.

A file of a skill folder is cut at its headings (or every SECTION_CHARS characters when it has none); for each question the sections are ranked by BM25 over the
question's words plus the names of the types and properties it mentions (code only: no model, no embedding), and the best few go into the prompt, under the same
size cap as before. The answer names the sections it used (file and heading). A small skill still goes in whole, as it did. The skill folders are invented here;
the model is the recorded-plan fake."""
import os
from unittest import mock
import json
import unittest

from ontology_poc_generator import convention_sections as cs
from ontology_poc_generator.skill_import import MAX_CHARS
from tests.test_agent_profiles import TWO_STEPS
from tests.test_ask_in_steps import QUESTION, PlanModel
from tests.test_skill_import import SKILLS, SkillCase, folder

MOTOR = ('## Motor products\n\nWhen a question is about 电机类产品 and the 客户 who bought them, count each customer once and name the product category first. '
         + 'Motor products are sold in pairs, so say 客户 and 产品 counts apart. ' * 12)
REFUND = ('## Refund desk\n\nA refund request is answered with the request number and the day it was received. Shipping fees are never refunded, and a parcel '
          'lost in transit is replaced at once. ' * 8)
TONE = ('## Tone\n\nWrite two plain sentences. Never use exclamation marks. Say amounts with the currency code after the number. ' * 12)
NOHEAD = 'plain words without any heading. ' * 120
BIG = f'---\nname: desk-rules\ndescription: Rules of the desk.\n---\n\n# Desk rules\n\n{MOTOR}\n\n{REFUND}\n\n{TONE}\n'


class SplitTests(unittest.TestCase):
    def test_a_file_is_cut_at_its_headings_and_the_front_matter_is_not_a_section(self):
        parts = cs.split('rules.md', BIG)
        self.assertEqual([p['heading'] for p in parts], ['Motor products', 'Refund desk', 'Tone'])   # the lone top heading holds no text of its own
        self.assertTrue(all(p['path'] == 'rules.md' for p in parts))
        self.assertNotIn('description: Rules of the desk.', ''.join(p['text'] for p in parts))
        self.assertTrue(parts[0]['text'].startswith('## Motor products'))

    def test_a_file_with_no_heading_is_cut_at_a_fixed_size_and_a_long_section_too(self):
        parts = cs.split('notes.txt', NOHEAD)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p['text']) <= cs.SECTION_CHARS for p in parts))
        self.assertEqual(''.join(p['text'] for p in parts), NOHEAD.strip())   # nothing lost, nothing added
        self.assertEqual([p['heading'] for p in parts][:2], ['', ''])
        long = '## Long\n\n' + 'word ' * 800
        pieces = cs.split('long.md', long)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(p['heading'] == 'Long' for p in pieces))
        self.assertTrue(all(len(p['text']) <= cs.SECTION_CHARS for p in pieces))

    def test_a_heading_inside_a_code_fence_does_not_cut(self):
        parts = cs.split('a.md', '## One\n\n```\n## not a heading\n```\n\n## Two\n\ntext\n')
        self.assertEqual([p['heading'] for p in parts], ['One', 'Two'])


class RetrieveTests(unittest.TestCase):
    SC = {'types': {'customer': {'content': {'name': '客户', 'english_name': 'customer', 'properties': [{'column': '城市'}]}}}}

    def sections(self):
        return cs.split('rules.md', BIG)

    def test_the_relevant_section_is_in_and_the_unrelated_ones_are_out(self):
        picked = cs.select(self.sections(), cs.terms('How many customers bought 电机类产品?', self.SC))
        self.assertEqual([p['heading'] for p in picked], ['Motor products'])

    def test_a_type_named_by_its_chinese_name_adds_its_english_name(self):
        text = '## Customers\n\nA customer is counted once whatever the number of orders. ' * 10
        other = '## Weather\n\nIt rains in spring and snows in winter. ' * 10
        picked = cs.select(cs.split('c.md', f'{text}\n\n{other}'), cs.terms('客户有多少？', self.SC))
        self.assertEqual([p['heading'] for p in picked], ['Customers'])

    def test_the_same_question_gives_the_same_sections(self):
        a = cs.select(self.sections(), cs.terms(QUESTION, self.SC))
        self.assertEqual(a, cs.select(self.sections(), cs.terms(QUESTION, self.SC)))

    def test_nothing_matches_nothing_goes_in_and_the_size_cap_holds(self):
        self.assertEqual(cs.select(self.sections(), cs.terms('zzz qqq', self.SC)), [])
        many = '\n\n'.join(f'## Part {i}\n\n' + 'motor ' * 250 for i in range(30))
        picked = cs.select(cs.split('m.md', many), cs.terms('motor', self.SC))
        self.assertLessEqual(sum(len(p['text']) for p in picked), MAX_CHARS)
        self.assertLessEqual(len(picked), cs.TOP)


class ReviewTests(unittest.TestCase):
    def test_a_short_name_is_matched_as_a_word_not_inside_another_word(self):
        sc = {'types': {'customer': {'content': {'name': '客户', 'english_name': 'customer', 'properties': [{'column': 'id', 'name': '客户编号'}, {'column': 'policy_amount', 'name': '保单金额'}]}}}}
        self.assertNotIn('客户', ''.join(cs.terms('Which motor products are valid?', sc)))   # "id" is inside "valid" only
        self.assertIn('保单', cs.terms('what is the policy amount?', sc))   # an underscore reads as a space, on both sides
        self.assertIn('编号', cs.terms('the id of a customer', sc))
        self.assertIn('编号', cs.terms('客户编号是什么', sc))

    def test_a_fence_closes_only_on_its_own_kind_and_an_inline_triple_backtick_opens_none(self):
        inline = '## One\n\n```SELECT 1``` returns a row.\n\n## Two\n\ntext\n\n## Three\n\nmore\n'
        self.assertEqual([p['heading'] for p in cs.split('a.md', inline)], ['One', 'Two', 'Three'])
        nested = '## One\n\n````\n```\n## not a heading\n```\n````\n\n## Two\n\ntext\n'
        self.assertEqual([p['heading'] for p in cs.split('b.md', nested)], ['One', 'Two'])
        tilde = '## One\n\n```\n~~~\n## still code\n```\n\n## Two\n\ntext\n'
        self.assertEqual([p['heading'] for p in cs.split('c.md', tilde)], ['One', 'Two'])

    def test_the_chunks_of_one_long_section_are_cited_once(self):
        parts = cs.split('long.md', '## Long\n\n' + 'word ' * 800)
        self.assertGreater(len(parts), 1)
        self.assertEqual(cs.cites('s', parts), [{'skill': 's', 'file': 'long.md', 'heading': 'Long'}])


class ServiceTests(SkillCase):
    @mock.patch.dict(os.environ, {'ONTOPOC_ASK_CALLS': '1'})   # no looks at the plan: the prompt is what it was before row 34 added its block
    def test_a_question_gets_only_the_relevant_sections_and_the_answer_cites_them(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            edited = self.import_skill(team['bob'], made, files=folder({'desk-rules/SKILL.md': BIG}))
            confirmed = self.confirm(team['ann'], edited)
            status, body = self.ask_through(team['vera'], made['id'])
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            prompt = model.prompts[-1]
            self.assertIn('Motor products are sold in pairs', prompt)
            self.assertNotIn('Shipping fees are never refunded', prompt)   # an unrelated section never reaches the prompt
            self.assertNotIn('Never use exclamation marks', prompt)
            self.assertIn('-----BEGIN IMPORTED SKILL TEXT-----', prompt)
            self.assertLessEqual(len(prompt[prompt.index('-----BEGIN IMPORTED SKILL TEXT-----'):]), MAX_CHARS + 2000)
            self.assertEqual(body['profile']['cited'], [{'skill': 'desk-rules', 'file': 'SKILL.md', 'heading': 'Motor products'}])
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertTrue(lines[-1]['prompt_version'].endswith('imported_skill.v1+skill_sections.v1'), lines[-1]['prompt_version'])
            kept = team['vera'].get(f'/api/workspace/ask/{body["id"]}')[1]
            self.assertEqual(kept['profile']['cited'], body['profile']['cited'])
            self.assertEqual(confirmed['state'], 'confirmed')

    def test_a_file_cannot_hide_a_marker_line_at_a_chunk_boundary(self):
        """Sections are cut at SECTION_CHARS, in the middle of a line if need be; import refuses a marker's words or a run of dashes anywhere in a file, so no cut can
        make one."""
        with self.service(gateway=PlanModel(TWO_STEPS)) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            for tail in ('-----BEGIN IMPORTED SKILL TEXT-----', 'END IMPORTED SKILL TEXT', '-----'):
                text = BIG + '\n' + 'x' * (cs.SECTION_CHARS - 2) + tail
                self.import_skill(team['bob'], made, 400, files=folder({'desk-rules/SKILL.md': text}))

    def test_a_question_that_matches_no_section_sends_none_and_cites_none(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            self.confirm(team['ann'], self.import_skill(team['bob'], made, files=folder({'desk-rules/SKILL.md': BIG})))
            status, body = self.ask_through(team['vera'], made['id'], 'zzz')
            self.assertEqual(status, 200, body)
            self.assertNotIn('Motor products are sold', model.prompts[-1])
            self.assertNotIn('Shipping fees', model.prompts[-1])
            self.assertEqual(body['profile']['cited'], [])



class WithLibraryTests(unittest.TestCase):
    """Stage-4 batch: a profile holding both a large imported skill and a library skill. Cutting the imported one to a question's sections keeps the library
    skill's block, as the profile's own block had it (agent_profiles.for_asking keeps `library` for convention_sections.retrieved)."""

    def test_the_library_skill_stays_when_the_imported_one_is_cut_to_its_sections(self):
        from ontology_poc_generator import agent_profiles
        content = {'style': {'language': 'en', 'brevity': 'short', 'units': ''}, 'instructions': '', 'english_name': 'desk', 'name': 'desk',
                   'imported': [{'name': 'desk-rules', 'files': [{'path': 'rules.md', 'text': BIG}]}]}
        library = [{'name': 'order-desk-tone', 'files': [{'path': 'SKILL.md', 'text': 'Answer in two sentences.'}]}]
        whole = agent_profiles.prompt_block(content, library)
        profile = {'content': content, 'library': library, 'block': whole, 'prompt_version': 'v', 'said': {}}
        cut = cs.retrieved(profile, 'How many customers bought 电机类产品?', RetrieveTests.SC)
        self.assertIn('Skill: order-desk-tone', cut['block'])
        self.assertIn('Motor products', cut['block'])
        self.assertNotIn('Refund desk', cut['block'])

    def test_a_cut_skill_with_no_matching_section_still_keeps_the_library_skill(self):
        from ontology_poc_generator import agent_profiles
        content = {'style': {'language': 'en', 'brevity': 'short', 'units': ''}, 'instructions': '', 'english_name': 'desk', 'name': 'desk',
                   'imported': [{'name': 'desk-rules', 'files': [{'path': 'rules.md', 'text': BIG}]}]}
        library = [{'name': 'order-desk-tone', 'files': [{'path': 'SKILL.md', 'text': 'Answer in two sentences.'}]}]
        profile = {'content': content, 'library': library, 'block': agent_profiles.prompt_block(content, library), 'prompt_version': 'v', 'said': {}}
        cut = cs.retrieved(profile, 'zzqx wvut?', RetrieveTests.SC)
        self.assertIn('Skill: order-desk-tone', cut['block'])
        self.assertNotIn('Skill: desk-rules', cut['block'])
        self.assertEqual(cut['said']['cited'], [])


if __name__ == '__main__':
    unittest.main()
