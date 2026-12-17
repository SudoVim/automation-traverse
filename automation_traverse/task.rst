.. _automation_traverse-task:

====
task
====

.. automodule:: automation_traverse.task

Classes
=======

.. autoclass:: Task
.. autoclass:: TaskMeta
.. autoclass:: TraceEntry
.. autoclass:: gather_debug
.. autoclass:: TaskSkip
   :show-inheritance:

Functions
=========

.. autofunction:: args_from_str

Status constants
================

Task execution sets :attr:`Task.status` to one of:

* ``RUN_SKIP`` – :exc:`TaskSkip` raised during setup/run
* ``RUN_SUCCESS`` – completed teardown with no prior failure
* ``RUN_FAIL`` – :exc:`AssertionError` during setup/run
* ``RUN_ERROR`` – any other exception during setup/run
* ``RUN_CATASTROPHIC`` – exception during teardown
