"""Synthetic local-only tests. No project files or credentials."""
from datetime import datetime
import io
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import disaster as d
import retention as policy


class Rotation(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.manager=d.Repository(self.root,self.root).opened(True)
        self.repo=self.manager.__enter__()
        self.addCleanup(self.manager.__exit__,None,None,None)
        self.now=1798416000
        self.shared=self.store(b'shared')
        self.names=[]

    def store(self,value):
        f=io.BytesIO(value)
        item=d.describe(f)
        self.repo.store(item,f)
        return item

    def make(self,age,full=False):
        created=self.now-age
        name=datetime.fromtimestamp(created,d.timezone.utc).strftime('%Y%m%dT%H%M%SZ-')+f'{age:012x}'
        db=self.store(name.encode())
        data=dict(format=4,id=name,database=db,programs=[self.shared],originals=[],created=created,registry=[],projects={})
        if full:data.update(platform=dict(objects={'grant':self.store(b'grant')}))
        with d.publish(self.repo.index/(name+'.enc')) as output:
            d.encrypt(self.repo.key,name,io.BytesIO(json.dumps(data).encode()),output)
        self.names.append(name)
        if full:policy.receipt(self.repo,name,self.repo.read(name)[1])
        return self.repo.object(db)

    def test_grace_shared_and_dry_run(self):
        self.make(2000000,True)
        old=self.make(30)
        for n in (20,10,0): self.make(n)
        preview=policy.rotate(self.repo,False,self.now)
        self.assertEqual(preview['retire'],1)
        self.assertEqual(len(self.repo.ids()),5)
        with patch.object(self.repo,'latest',return_value={'state':'ok'}):
            self.assertEqual(policy.rotate(self.repo,True,self.now),preview)
            self.assertTrue(old.is_file())
            self.assertIn(self.names[0],self.repo.ids())
            self.now+=policy.GRACE-1
            self.make(0)
            self.assertEqual(policy.rotate(self.repo,True,self.now)['expire'],0)
            self.now+=2
            self.assertEqual(policy.rotate(self.repo,True,self.now)['expire'],1)
            self.assertFalse(old.exists())
            self.assertTrue(self.repo.object(self.shared).is_file())
            for n in self.repo.ids():self.repo.check(self.repo.read(n)[0])

    def test_missing_drill_and_corrupt_object_block(self):
        self.make(0)
        with self.assertRaisesRegex(d.Failure,'verify_before_rotation'):
            policy.rotate(self.repo,True,self.now)
        self.make(10,True)
        path=self.repo.object(self.shared)
        body=path.read_bytes()
        path.write_bytes(body[:-1]+bytes([body[-1]^1]))
        with self.assertRaises(d.InvalidTag):policy.rotate(self.repo,True,self.now)
        self.assertEqual(len(self.repo.ids()),2)

    def test_policy_bounds(self):
        rows=[dict(created=self.now-n*3600,id=n,platform=n in (200,500,700)) for n in range(2800)]
        chosen=policy.keep(rows,self.now)
        self.assertTrue({0,1,2,200,500}<=chosen)
        self.assertLessEqual(len(chosen),19)

    def test_reactivate_only_with_original_digest(self):
        self.make(15,True)
        self.make(12)
        retired=self.names[-1]
        original=self.repo.read(retired)[1]
        for n in (10,3,0):self.make(n)
        with patch.object(self.repo,'latest',return_value={'state':'ok'}):
            policy.rotate(self.repo,True,self.now)
        self.assertNotIn(retired,self.repo.ids())
        with self.assertRaisesRegex(d.Failure,'wrong_digest'):
            policy.recover_manifest(self.repo,retired,'0'*64)
        policy.recover_manifest(self.repo,retired,original)
        self.assertIn(retired,self.repo.ids())

    def test_do_not_retire_on_stale_authorization(self):
        self.make(10,True)
        for n in (5,4,3,2,1):self.make(n)
        with patch.object(self.repo,'latest',return_value={'state':'stale'}):
            with self.assertRaisesRegex(d.Failure,'verify_before_rotation'):
                policy.rotate(self.repo,True,self.now)
        self.assertEqual(len(self.repo.ids()),6)

    def test_no_symlink_or_unknown_file(self):
        self.make(0,True)
        (self.repo.index/'unexpected').symlink_to(self.repo.secret)
        with self.assertRaisesRegex(d.Failure,'unexpected_manifest'):policy.rotate(self.repo,True,self.now)
