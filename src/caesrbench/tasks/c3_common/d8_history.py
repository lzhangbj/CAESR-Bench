"""Disk-backed development history; no hidden request/action-count quota."""
from pathlib import Path
import pickle
import sqlite3
import tempfile


class RequestDigests:
    def __init__(self):
        self.directory=tempfile.TemporaryDirectory(prefix='d8_requests_')
        self.db=sqlite3.connect(str(Path(self.directory.name)/'seen.sqlite'),check_same_thread=False)
        self.db.execute('CREATE TABLE seen (id TEXT PRIMARY KEY, digest TEXT NOT NULL)')
    def __contains__(self,key):return self.db.execute('SELECT 1 FROM seen WHERE id=?',(key,)).fetchone() is not None
    def __getitem__(self,key):
        row=self.db.execute('SELECT digest FROM seen WHERE id=?',(key,)).fetchone()
        if row is None:raise KeyError(key)
        return row[0]
    def __setitem__(self,key,value):
        self.db.execute('INSERT INTO seen VALUES (?,?)',(key,value));self.db.commit()
    def close(self):self.db.close();self.directory.cleanup()


class Checkpoints:
    def __init__(self):
        self.directory=tempfile.TemporaryDirectory(prefix='d8_checkpoints_');self.count=0
    def __len__(self):return self.count
    def _path(self,index):return Path(self.directory.name)/str(index)
    def __getitem__(self,index):
        if index<0:index+=self.count
        if not 0<=index<self.count:raise IndexError(index)
        with self._path(index).open('rb') as f:return pickle.load(f)
    def append(self,value):
        with self._path(self.count).open('wb') as f:pickle.dump(value,f,protocol=5)
        self.count+=1
    def __setitem__(self,index,value):
        if index<0:index+=self.count
        if not 0<=index<self.count:raise IndexError(index)
        p=self._path(index);temp=p.with_suffix('.tmp')
        with temp.open('wb') as f:pickle.dump(value,f,protocol=5)
        temp.replace(p)
    def __delitem__(self,key):
        if not isinstance(key,slice) or key.stop is not None or key.step is not None:raise ValueError('Only branch suffix deletion supported')
        start=key.start
        if not 0<=start<=self.count:raise IndexError(start)
        for i in range(start,self.count):self._path(i).unlink()
        self.count=start
    def close(self):self.directory.cleanup()
