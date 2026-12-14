"""A re-run honours the version a profile pins, as a call does: a token re-runs, under a profile that pins f@1, records of version 1 only (and runs that version),
never a record of the latest; a profile that pins nothing keeps the old rule (the latest version, or 409 superseded)."""
from tests.test_profile_functions import CODE_V2, DESK, FUNCTION, AskFunctionCase

URL = '/api/workspace/functions'


class PinnedRerunTests(AskFunctionCase):
    def second_version(self, team):
        shown = team['ann'].get(f'{URL}/order_amounts')[1]
        self.assertEqual(team['ann'].post(f'{URL}/update', {'id': 'order_amounts', 'version': shown['version'], 'code': CODE_V2})[0], 200)
        shown = team['bob'].get(f'{URL}/order_amounts')[1]
        self.assertEqual(team['bob'].post(f'{URL}/confirm', {'id': 'order_amounts', 'version': shown['version']})[0], 200)

    def test_a_token_reruns_under_a_pinning_profile_the_pinned_version_only(self):
        with self.service() as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            pinned = self.confirmed(team, **{**DESK, 'english_name': 'pinned_desk', 'functions': ['order_amounts@1']})
            plain = self.confirmed(team, **DESK)
            bob, token = team['bob'], self.bearer(team['admin'], self.user_id(team['admin'], 'bob'))
            old = bob.post(f'{URL}/call', {'function': 'order_amounts', 'profile': 'pinned_desk'}, **token)[1]['record']
            self.second_version(team)
            new = bob.post(f'{URL}/call', {'function': 'order_amounts'})[1]['record']   # the page: the latest, version 2
            self.assertEqual((old['function_version'], new['function_version']), (1, 2))
            status, again = bob.post(f'{URL}/rerun', {'record': old['id'], 'profile': 'pinned_desk'}, **token)
            self.assertEqual((status, again['record']['function_version'], again['record']['identical']), (200, 1, True), again)   # the pinned version, though 2 is latest
            status, refused = bob.post(f'{URL}/rerun', {'record': new['id'], 'profile': 'pinned_desk'}, **token)
            self.assertEqual((status, refused['code']), (409, 'superseded'), refused)   # the profile grants version 1 only
            status, refused = bob.post(f'{URL}/rerun', {'record': old['id'], 'profile': plain['id']}, **token)
            self.assertEqual((status, refused['code']), (409, 'superseded'), refused)   # no pin: the old rule, latest only
            fresh = bob.post(f'{URL}/call', {'function': 'order_amounts', 'profile': plain['id']}, **token)[1]['record']
            self.assertEqual(bob.post(f'{URL}/rerun', {'record': fresh['id'], 'profile': plain['id']}, **token)[0], 200)
