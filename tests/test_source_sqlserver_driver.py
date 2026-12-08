"""The parts of python-tds (pytds) that source_connect takes over, checked on the installed package: when they move in a new release, this fails instead of the
guard going quiet. pyproject holds the driver to the release these were read from. Skipped where the driver is not installed (CI installs no [sources])."""
import importlib.util
import inspect
import unittest

from ontology_poc_generator import source_connect


@unittest.skipUnless(importlib.util.find_spec('pytds'), 'python-tds is not installed')
class InstalledDriverTests(unittest.TestCase):
    def test_pytds_dials_a_route_through_its_module_socket_and_does_tls_through_its_tls_module(self):
        import pytds
        from pytds import tds_session, tds_socket
        connect = inspect.getsource(pytds._connect)
        self.assertIn('socket.create_connection(', connect)   # the only dial: with a socket handed in, a route is what reaches it (_NoDial refuses it)
        self.assertIn('sock=None', connect)   # a route connects again without the socket that was handed in
        self.assertIn('tls.create_context(cafile)', inspect.getsource(pytds.connect))   # the context goes in as the CA
        self.assertIn('tls.OPENSSL_AVAILABLE', inspect.getsource(pytds.connect))
        self.assertIn('tls.establish_channel(self)', inspect.getsource(tds_session._TdsSession.parse_prelogin))
        self.assertIn('tls.revert_to_clear', inspect.getsource(tds_socket._TdsSocket.login))   # login-only encryption, which SqlServer never asks for
        self.assertEqual(list(inspect.signature(pytds.connect).parameters)[:4], ['dsn', 'database', 'user', 'password'])
        for name in ('sock', 'cafile', 'readonly', 'autocommit', 'login_timeout', 'timeout', 'disable_connect_retry', 'appname', 'port'):
            self.assertIn(name, inspect.signature(pytds.connect).parameters)

    def test_the_guard_takes_hold_of_the_real_module(self):
        driver = source_connect._tds_driver()
        self.assertIsInstance(driver.socket, source_connect._NoDial)
        self.assertIs(driver.tls.establish_channel, source_connect._tds_channel)
        self.assertTrue(driver.tls.OPENSSL_AVAILABLE)
        with self.assertRaises(source_connect.SourceError):
            driver.socket.create_connection(('10.0.0.9', 1433), 1)


if __name__ == '__main__':
    unittest.main()
