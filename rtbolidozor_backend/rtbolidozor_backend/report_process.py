"""Vypocetni proces pro reports.make_recent.

Novy proces nacte tenhle modul drive, nez je Django pripravene, proto tu modely nejsou.
"""
import multiprocessing
import os
import threading


def _end_with_parent():
    multiprocessing.parent_process().join()
    os._exit(1)


def start():
    threading.Thread(target=_end_with_parent, daemon=True).start()
    import django
    django.setup()


def make_one(pk):
    from . import reports
    return reports.make_one(pk)
