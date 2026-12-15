.. _automation_traverse:

.. module:: automation_traverse

====================
Automation Traverse
====================

The main workflow is:

1. Subclass :class:`task.Task`, optionally setting ``DISCOVER``, ``ARGUMENTS``,
   ``CONFIG_DEFAULTS``, and ``PRESENTED_ATTRS``.
2. Put runnable tasks into a :class:`runner.RunnerGraph`.
3. Attach one or more :class:`emitters.Emitter` implementations via
   :class:`runner.RunOptions` and call :meth:`runner.RunnerGraph.run`.
4. For a batch of tasks, submit them with :meth:`manager.TaskManager.queue_task`
   and await :meth:`manager.TaskManager.run_until_idle`. A process that stays
   up uses :meth:`manager.TaskManager.start_runner`. See
   :ref:`automation_traverse-manager`.

Parent classes listed by :class:`task.TaskMeta` become graph parents. Children
that pass the same parent arguments share one parent node. Each child logs
through that parent's context and keeps its own config. A presented entity
stays on the context that created it, so config read through that entity is
the parent's, not the child's. The base :class:`task.Task` node is skipped
during execution to avoid empty log spam.
Discovery via :func:`discover.walk_tasks` only yields classes with
``DISCOVER = True`` unless ``discover_all`` is set.


.. toctree::
    :maxdepth: 1

    task
    runner
    manager
    asserter
    discover
    context
    emitters/index
