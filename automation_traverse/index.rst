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

Parent classes listed by :class:`task.TaskMeta` become graph parents. The base
:class:`task.Task` node is skipped during execution to avoid empty log spam.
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
