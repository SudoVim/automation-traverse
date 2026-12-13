.. _automation_traverse-manager:

=======
manager
=======

.. automodule:: automation_traverse.manager

.. note::

   :meth:`TaskManager.queue_task` places the task on :attr:`TaskManager.queue`
   and returns a :class:`TaskTracker`. :meth:`TaskManager.start_runner` waits
   for that queue, runs the graph, and admits further tasks between nodes.
   Finished nodes are removed with :meth:`RunnerGraph.clean_graph`.

Classes
=======

.. autoclass:: TaskManager
.. autoclass:: TaskTracker
