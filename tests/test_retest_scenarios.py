"""Which test cases to rerun after a requirement document changes: acceptance scenarios for case reach (case_reach, D30), run through the service.

An invented clear-well plant controller. A shared definition holds one number (water counts as disinfected after at least 30 min of chlorine contact); rules
refer to it, rules refer to those, and one unrelated rule (the filter alarm above 4 NTU of turbidity) has its own number that never changes. Each scenario
builds the workspace through the HTTP API (a vocabulary type, the document confirmed, the rule items proposed and confirmed, a case set uploaded as a
dataset with one case per rule on its boundary, each citing its rule's clause), uploads and confirms a new version that changes only the shared number (30
to 40 min; scenario renumber_only gives one clause a new number instead), and asks GET /api/workspace/case-check/change-reach for the changed document.

The expected outcome of every case is written below from first principles, before anything was run: which cases' expectations really change when the number
changes, which do not. Every boundary case puts the contact time at 30 min, held on version 1 (at least 30) and not on version 2 (at least 40), so every
case resting on the definition, however it rests on it, expects something else now. The filter case never sets the contact time: nothing it rests on moved.
Labels are case reach's own (case_reach.LABELS), plus "unaffected" and "cannot_tell" for its two other lists. The asserts are exact: no rerun missing, no
unrelated case included.

No model is called anywhere (the service runs on a gateway that fails on any call)."""

# (case, label, why) per scenario. TC-DEF cites the definition, TC-L<n> the rule n links down the chain from it, TC-UNREL the filter rule.
EXPECTED = {
    'links_complete': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved: 30 min held on version 1 and does not on version 2'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition: the outlet opened at 30 min and does not now'),
        ('TC-L2', 'expectation_may_change', 'cites a rule that refers to that rule: what it rests on two links down moved'),
        ('TC-UNREL', 'unaffected', 'the filter rule has its own number, unchanged, and the case never sets the contact time'),
    ],
    'copied_value': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition'),
        ('TC-L2', 'expectation_may_change', 'cites a rule that restates the old 30 min on the same term and unit instead of referring: it may copy the old value, '
                                            'and a person must say whether it should have followed the definition'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'renumber_only': [
        ('TC-DEF', 'renumber_only', 'the definition got a new number with the same words: only the citation is stale'),
        ('TC-L1', 'unaffected', 'cites an unchanged clause; the item it refers to kept its words and its number 30'),
        ('TC-L2', 'unaffected', 'cites an unchanged clause; nothing it rests on changed in meaning'),
        ('TC-UNREL', 'unaffected', 'cites an unchanged clause'),
    ],
    'six_level_chain': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        *[(f'TC-L{n}', 'expectation_may_change', f'cites the rule {n} reference{"s" if n > 1 else ""} down from the definition: it rests on the moved number')
          for n in range(1, 7)],
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_links_complete': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition (in its own document), whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule (rules document) that refers to the definition (definitions document): the reference crosses documents'),
        ('TC-L2', 'expectation_may_change', 'cites a rule that refers to that rule'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_copied_value': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition across documents'),
        ('TC-L2', 'expectation_may_change', 'cites a rule in the other document that restates the old 30 min instead of referring: it may copy the old value'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_six_level_chain': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        *[(f'TC-L{n}', 'expectation_may_change', f'cites the rule {n} reference{"s" if n > 1 else ""} down from the definition, across documents')
          for n in range(1, 7)],
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'cycle': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that holds when the definition holds or when the cycle partner holds: on version 2 at 30 min only the '
                                            'cycle could hold it, which nothing starts'),
        ('TC-L2', 'expectation_may_change', 'cites the cycle partner, which reads the first rule: it rests on the definition through the cycle'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'diamond': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites one of the two rules that refer to the definition'),
        ('TC-L1B', 'expectation_may_change', 'cites the other rule that refers to the definition'),
        ('TC-L2', 'expectation_may_change', 'cites the rule that reads both: two paths to the moved number, listed once'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
}
