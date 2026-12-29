import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pirten_native import lifecycle as lc, settings


def app(v):
    return (b'#!/usr/bin/python3 -I\nimport sys\nif sys.argv[1]=="--version": print("Pirten Native '+
            v.encode()+b'")\n')


class LocalVersions(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ,HOME=temp.name))
        self.enterContext(lc.lock(True))
        lc.target().parent.mkdir(mode=0o700)
        self.old=app('0.4.0')
        self.raw=b'groups=["rust"]\n'
        self.new=settings.migrate(self.raw)
        settings.private(settings.location().parent)
        settings.write(settings.location(),self.raw)
        settings.write(lc.target(),self.old,0o700)

    def switch(self):
        self.assertEqual(lc.switch(app('0.8.0'),self.new,'0.8.0',self.old,self.raw),'0.8.0')

    def test_exchange_and_restore(self):
        self.switch()
        self.assertEqual(lc.target().read_bytes(),app('0.8.0'))
        self.assertEqual(lc.target().stat().st_mode&0o777,0o700)
        self.assertEqual(settings.read(settings.location()),self.new)
        self.assertEqual(lc.rollback(False),'0.4.0')
        self.assertEqual(lc.target().read_bytes(),self.old)
        self.assertEqual(settings.location().read_bytes(),self.raw)

    def test_config_changed_or_bad_backup(self):
        self.switch()
        modified=self.new+b'# user change\n'
        settings.write(settings.location(),modified)
        with self.assertRaises(lc.MaintenanceError): lc.rollback(False)
        self.assertEqual(settings.location().read_bytes(),modified)
        self.assertEqual(lc.rollback(True),'0.4.0')
        self.assertEqual(lc.fetch(lc.record(lc.store()/'installed.json')['previous'])[1],modified)
        (lc.store()/'objects'/lc.digest(app('0.8.0'))).write_bytes(b'tampered')
        with self.assertRaises(lc.MaintenanceError): lc.rollback(False)

    def test_failure_before_or_during_switch(self):
        with self.assertRaises(lc.MaintenanceError):
            lc.switch(app('0.7.0'),self.new,'0.8.0',self.old,self.raw)
        with self.assertRaises(lc.MaintenanceError):
            with lc.lock(False): self.fail()
        original=settings.write
        def fail(path,blob,*args):
            if path==lc.target() and blob!=self.old: raise OSError('synthetic disk error')
            return original(path,blob,*args)
        with patch.object(settings,'write',side_effect=fail),self.assertRaises(OSError): self.switch()
        self.assertEqual(lc.target().read_bytes(),self.old)
        self.assertEqual(settings.location().read_bytes(),self.raw)
        self.assertFalse((lc.store()/'pending.json').exists())

    def test_recover_partial_write_without_overwrite(self):
        previous=lc.archive(self.old,self.raw)
        lc.put(lc.store()/'pending.json',{'previous':{},'before':previous,'after':lc.pair(app('0.8.0'),self.new)})
        settings.write(settings.location(),self.new+b'# manually modified\n')
        with settings.lock(),self.assertRaises(lc.MaintenanceError): lc.recover()
        self.assertTrue((lc.store()/'pending.json').exists())
        settings.write(settings.location(),self.new)
        with settings.lock(): self.assertTrue(lc.recover())
        self.assertEqual(settings.location().read_bytes(),self.raw)
        with settings.lock(): self.assertFalse(lc.recover())

    def test_safety(self):
        for v in ('1.0',None,'1.0.1-rc1','000.2.1','1.0.0\n','١.2.3'):
            with self.assertRaises(lc.MaintenanceError): lc.version(v)
        self.assertGreater(lc.version('1.10.0'),lc.version('1.9.99'))
        with self.assertRaises(lc.MaintenanceError): lc.safe(lc.target(),4)
        os.link(lc.target(),lc.target().with_name('duplicate'))
        with self.assertRaises(lc.MaintenanceError): lc.safe(lc.target())
