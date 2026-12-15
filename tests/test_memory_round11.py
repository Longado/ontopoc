"""Memory items, round 12: an agent profile has a scope, and no memory goes into the prompt of an ask through one.

A profile always names at least one object type (scope.types is required), so memory reaches plain asks only; the scope-matching code of the earlier rounds is gone."""
from tests.test_agent_profiles import PROFILE
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import MemoryCase, MemoryModel
from tests.test_memory_round5 import PLAIN

ORDER_ONLY = {**PROFILE, 'english_name': 'order_desk', 'name': 'Order desk', 'scope': {'types': ['order'], 'relations': [], 'views': [], 'measures': []}}


class ProfileHasNoMemoryTests(MemoryCase):
    def test_a_scoped_profile_prompt_holds_no_memory_and_a_plain_ask_holds_it(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            made = self.ok(ann.post('/api/workspace/profiles', ORDER_ONLY))
            self.ok(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            self.decide(bob, desk, against=self.against(answer))   # a note on orders, in the profile's own scope
            self.assertIn('TEAM MEMORY', self.prompt_of(model, ann))   # a plain ask holds it
            self.ok(ann.post('/api/workspace/ask', {'question': AMOUNT_QUESTION, 'profile': 'order_desk', 'writes': 'steps'}))
            self.assertNotIn('TEAM MEMORY', model.prompts[-1])   # a profile with a scope holds none
            self.assertNotIn(PLAIN['text'], model.prompts[-1])
            self.assertEqual(ann.post('/api/workspace/profiles', {**ORDER_ONLY, 'english_name': 'bare', 'scope': {'types': [], 'relations': [], 'views': [], 'measures': []}})[0], 400)   # there is no profile without a scope
