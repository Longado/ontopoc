"""Form settings of an action (stage 1.2): parameters in collapsible groups, extra parameters, a submit label and a success message.

They are the definition's `form`: stored with it, shown on every read of the action, kept by an update that does not send them, and a change to them is a
change to what people are shown, so a confirmed action goes back to waiting for a second person. Invented data of test_row_rule_leaks (orders O1..O6)."""
import unittest
from urllib.parse import quote

from tests.test_row_rule_leaks import LeakCase
from tests.test_row_rule_leaks_undo import EN, SET_AMOUNT

FORM = {'groups': [{'title': 'Price', 'columns': ['amount'], 'open': True}], 'extra': [{'label': 'Ticket no.', 'required': True}],
        'submit_label': 'Correct the price', 'success_message': 'Sent for approval.'}
WITH_FORM = {**SET_AMOUNT, 'name': 'Set amount (form)', 'form': FORM}


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(FormSettingsTests(name) for name in vars(FormSettingsTests) if name.startswith('test_'))


class FormSettingsTests(LeakCase):
    def put(self, team, action):
        status, body = team['ann'].post('/api/workspace/actions', action, **EN)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/actions/' + quote(action['name']), **EN)[1]
        self.assertEqual(team['bob'].post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})[0], 200)
        return team['ann'].get('/api/workspace/actions/' + quote(action['name']), **EN)[1]

    def test_the_settings_are_kept_and_shown_with_the_action(self):
        with self.service() as (base, out):
            team = self.world(base)
            shown = self.put(team, WITH_FORM)
            self.assertEqual(shown['form'], FORM)
            listed = team['ann'].get('/api/workspace/actions?type=order', **EN)[1]['actions']
            self.assertEqual([a['form'] for a in listed if a['name'] == WITH_FORM['name']], [FORM])
            plain = self.put(team, {**SET_AMOUNT, 'name': 'Plain'})
            self.assertEqual(plain['form'], {})

    def test_what_does_not_fit_is_refused_with_the_reason(self):
        with self.service() as (base, out):
            team = self.world(base)
            bad = {
                'a column that is no parameter': {**FORM, 'groups': [{'title': 'X', 'columns': ['status']}]},
                'a column in two groups': {**FORM, 'groups': [{'title': 'A', 'columns': ['amount']}, {'title': 'B', 'columns': ['amount']}]},
                'six groups': {**FORM, 'groups': [{'title': f'G{i}', 'columns': []} for i in range(6)]},
                'a group without a title': {**FORM, 'groups': [{'title': ' ', 'columns': ['amount']}]},
                'four extra parameters': {**FORM, 'extra': [{'label': f'E{i}'} for i in range(4)]},
                'an extra label too long': {**FORM, 'extra': [{'label': 'x' * 41}]},
                'a label with a line break': {**FORM, 'submit_label': 'a\nb'},
                'a message too long': {**FORM, 'success_message': 'x' * 201},
                'not an object': ['groups'],
                'an unknown setting': {**FORM, 'colour': 'red'},
                'groups that are false': {**FORM, 'groups': False},
                'groups that are an object': {**FORM, 'groups': {}},
                'columns that are 0': {**FORM, 'groups': [{'title': 'X', 'columns': 0}]},
                'extra that is an empty string': {**FORM, 'extra': ''},
                'open as text': {**FORM, 'groups': [{'title': 'X', 'columns': ['amount'], 'open': 'false'}]},
                'required as a number': {**FORM, 'extra': [{'label': 'T', 'required': 1}]},
                'a carriage return': {**FORM, 'submit_label': 'a\rb'},
                'a carriage return in a message': {**FORM, 'success_message': 'a\rb'},
            }
            for what, form in bad.items():
                status, body = team['ann'].post('/api/workspace/actions', {**SET_AMOUNT, 'name': 'Bad one', 'form': form}, **EN)
                self.assertEqual(status, 400, (what, body))
                self.assertTrue(body['error'], what)

    def test_a_chain_groups_its_parameters_by_step_and_column(self):
        with self.service() as (base, out):
            team = self.world(base)
            chain = {'name': 'Chain form', 'type': 'order', 'kind': 'chain', 'steps': [{'op': 'set', 'properties': ['amount']}],
                     'form': {'groups': [{'title': 'Step one', 'columns': ['1:amount']}]}}
            status, body = team['ann'].post('/api/workspace/actions', chain, **EN)
            self.assertEqual(status, 200, body)
            status, body = team['ann'].post('/api/workspace/actions', {**chain, 'name': 'Chain bad', 'form': {'groups': [{'title': 'S', 'columns': ['amount']}]}}, **EN)
            self.assertEqual(status, 400, body)

    def test_an_update_that_does_not_send_them_keeps_them_and_a_changed_one_goes_back_to_waiting(self):
        with self.service() as (base, out):
            team = self.world(base)
            shown = self.put(team, WITH_FORM)
            ann = team['ann']
            same = {k: v for k, v in WITH_FORM.items() if k != 'form'}
            status, body = ann.post('/api/workspace/actions/update', {**same, 'id': WITH_FORM['name'], 'version': shown['version'], 'description': 'A price corrected, again'}, **EN)
            self.assertEqual(status, 200, body)
            kept = ann.get('/api/workspace/actions/' + quote(WITH_FORM['name']), **EN)[1]
            self.assertEqual(kept['form'], FORM)
            status, body = ann.post('/api/workspace/actions/update', {**WITH_FORM, 'id': WITH_FORM['name'], 'version': kept['version'], 'form': {**FORM, 'submit_label': 'Fix price'}}, **EN)
            self.assertEqual(status, 200, body)
            self.assertIn('the form settings', body['reset'])
            changed = ann.get('/api/workspace/actions/' + quote(WITH_FORM['name']), **EN)[1]
            self.assertEqual((changed['state'], changed['form']['submit_label']), ('checked', 'Fix price'))

    def test_the_settings_can_be_cleared_and_an_omitting_caller_keeps_them_checked(self):
        with self.service() as (base, out):
            team = self.world(base)
            shown = self.put(team, {**WITH_FORM, 'properties': ['amount', 'status']})
            ann = team['ann']
            url = '/api/workspace/actions/' + quote(WITH_FORM['name'])
            base_update = {**WITH_FORM, 'properties': ['amount', 'status'], 'id': WITH_FORM['name'], 'version': shown['version']}
            # a caller that omits the settings while dropping the grouped property is refused, whatever is on file
            gone = {k: v for k, v in base_update.items() if k != 'form'}
            status, body = ann.post('/api/workspace/actions/update', {**gone, 'properties': ['status']}, **EN)
            self.assertEqual(status, 400, body)
            # the page sends {} to clear them: they are gone and the action goes back to waiting
            status, body = ann.post('/api/workspace/actions/update', {**base_update, 'properties': ['status'], 'form': {}}, **EN)
            self.assertEqual(status, 200, body)
            self.assertIn('the form settings', body['reset'])
            self.assertEqual(ann.get(url, **EN)[1]['form'], {})


if __name__ == '__main__':
    unittest.main()
