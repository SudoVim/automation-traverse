.. _automation_traverse-manager:

=======
manager
=======

.. automodule:: automation_traverse.manager

.. note::

   :class:`TaskManager` is unfinished work-in-progress.
   :meth:`TaskManager.queue_task` creates a :class:`TaskTracker` but does **not**
   place the task on :attr:`TaskManager.queue`. Prefer
   :class:`automation_traverse.runner.RunnerGraph` for production runs.

Classes
=======

.. autoclass:: TaskManager
.. autoclass:: TaskTracker
