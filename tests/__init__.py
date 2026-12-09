import os
import sys
import unittest

os.environ.setdefault("ONTOPOC_DEV", "1")   # the tests start services with --no-auth, which is refused without it

# Check D-1 (src/ontology_poc_generator/model_text.py): every test runs with model text marked at the door and checked
# at the exits. Set before the product is imported, since the module reads it once.
os.environ.setdefault("ONTOPOC_MODEL_TEXT_CHECK", "1")

from ontology_poc_generator import model_text   # noqa: E402

model_text.enable(os.environ["ONTOPOC_MODEL_TEXT_CHECK"])   # the product may have been imported before this package

_run = unittest.TestCase.run
SEEN: list[tuple[str, str]] = []   # (test, leak): what a survey run with ONTOPOC_MODEL_TEXT_CHECK=collect lists


def known_leak(*defects):
    """Mark a test that runs into a known finding of model_text.DEFECTS (a defect, or a deliberate gap against D-1): while it runs, a leak that matches is counted,
    not raised, so the rest of the test still checks what it checks. The test fails when the defect is no longer seen:
    then the mark (and the defect's entry) come out."""
    def mark(test):
        test.__model_text_known__ = defects
        return test
    return mark


def _checked_run(self, result=None):
    """Fail a test if model text reached an exit, even when the product's own broad except (a 500 reply, a background
    job) swallowed the raise. A test starts with only what its class's setUpClass marked: a sentence one test's fake
    wrote is not held against a person who types the same words in the next."""
    model_text.reset(_class_marks.get(type(self)))
    before = len(model_text.LEAKS)
    known = getattr(getattr(self, self._testMethodName, None), '__model_text_known__', ())
    model_text.TOLERATED[:] = known
    del model_text.SEEN_ALLOWED[:]
    del model_text.TOLERATED_SEEN[:]
    try:
        outcome = _run(self, result)
    finally:
        model_text.TOLERATED[:] = []
    leaks = model_text.LEAKS[before:]
    gone = [d for d in known if d not in model_text.TOLERATED_SEEN]
    if gone and result is not None and model_text._MODE == '1':
        try:
            raise AssertionError(f'known model-text finding {", ".join(gone)} was not seen: if it is fixed, take the mark off')
        except AssertionError:
            result.addFailure(self, sys.exc_info())
    SEEN.extend((self.id(), leak) for leak in leaks)
    expected = getattr(getattr(self, self._testMethodName, None), '__unittest_expecting_failure__', False)
    if leaks and result is not None and model_text._MODE == '1' and not expected:
        try:
            raise model_text.ModelTextLeak('; '.join(leaks[:3]))
        except model_text.ModelTextLeak:
            result.addFailure(self, sys.exc_info())
    return outcome


_class_setup = unittest.suite.TestSuite._handleClassSetUp


_class_marks: dict = {}


def _fresh_class(self, test, result):
    """What a class's setUpClass marks is kept for each of its tests."""
    if test.__class__ is not getattr(result, '_previousTestClass', None):
        model_text.reset()
        _class_setup(self, test, result)
        _class_marks[test.__class__] = model_text.noted()
        return None
    return _class_setup(self, test, result)


def _checked_tool(name, fn):
    """An MCP tool function checked at its own boundary: tests that call mcp_server.ask(...) directly pass the exit too."""
    def tool(service, arguments):
        model_text.typed(arguments)
        result = fn(service, arguments)
        model_text.check('mcp', name, result)
        return result
    tool.__name__, tool.__doc__, tool.__wrapped__ = fn.__name__, fn.__doc__, fn
    return tool


def _check_tools():
    from ontology_poc_generator import mcp_server
    for t in mcp_server.TOOLS:
        fn = t['fn']
        if hasattr(fn, '__wrapped__'):
            continue
        t['fn'] = _checked_tool(t['name'], fn)
        if getattr(mcp_server, fn.__name__, None) is fn:
            setattr(mcp_server, fn.__name__, t['fn'])


if model_text.ENABLED:
    _check_tools()
    unittest.TestCase.run = _checked_run
    unittest.suite.TestSuite._handleClassSetUp = _fresh_class


# The heavy-work probe (tests/heavy_probe.py): on around every class of a route module as it runs, so those tests are watched without a second run of them.
_probe_class_setup = unittest.suite.TestSuite._handleClassSetUp
_probe_teardown = unittest.suite.TestSuite._tearDownPreviousClass
_probe_run = unittest.TestCase.run


def _probe_class(self, test, result):
    if test.__class__ is not getattr(result, '_previousTestClass', None):
        from tests import heavy_probe, reader_probe
        heavy_probe.class_started(test.__class__, result)
        reader_probe.class_started(test.__class__, result)   # the reader probe (tests/reader_probe.py), on the heavy probe's connections when both are on
    return _probe_class_setup(self, test, result)


def _probe_end_class(self, test, result):
    changed = getattr(result, '_previousTestClass', None) is not None and (test is None or test.__class__ is not result._previousTestClass)
    try:
        return _probe_teardown(self, test, result)
    finally:
        if changed and getattr(result, '_reader_probe', None) is not None:
            from tests import reader_probe
            reader_probe.class_ended(result)
        if changed and getattr(result, '_heavy_probe', None) is not None:
            from tests import heavy_probe
            heavy_probe.class_ended(result)


def _probe_test(self, result=None):
    if result is None or (getattr(result, '_heavy_probe', None) is None and getattr(result, '_reader_probe', None) is None):
        return _probe_run(self, result)
    from tests import heavy_probe, reader_probe
    heavy_probe.before_test(result)
    try:
        return _probe_run(self, result)
    finally:
        reader_probe.after_test(self, result)
        heavy_probe.after_test(self, result)


unittest.suite.TestSuite._handleClassSetUp = _probe_class
unittest.suite.TestSuite._tearDownPreviousClass = _probe_end_class
unittest.TestCase.run = _probe_test
