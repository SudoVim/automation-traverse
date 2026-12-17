.. _automation_traverse:

.. module:: automation_traverse

====================
Automation Traverse
====================

The main workflow is:

1. Subclass :class:`task.Task`, optionally setting ``DISCOVER``, ``ON_DEMAND``,
   ``ARGUMENTS``, ``CONFIG_DEFAULTS``, and ``PRESENTED_ATTRS``.
2. Put runnable tasks into a :class:`runner.RunnerGraph`.
3. Attach one or more :class:`emitters.Emitter` implementations via
   :class:`runner.RunOptions` and call :meth:`runner.RunnerGraph.run`.
   The call returns a :class:`runner.RunResult`. The result is true when
   the run succeeded, and each task's status and error text are on it.
   :class:`emitters.memory.MemoryEmitter` keeps the bytes written with
   ``log_file`` so they can be read after the call returns.
   :meth:`runner.RunnerGraph.through_setup` runs one task through setup,
   including its parents, and hands back the live task before ``run``.
   Closing that task tears it and those parents down.
   :meth:`task.Task.checkpoint` records a trace entry and runs
   ``gather_debug`` methods while the run is still on that state.
   ``debug=True`` still means the debugger and stays separate from that
   collection.
4. For a batch of tasks, submit them with :meth:`manager.TaskManager.queue_task`
   and await :meth:`manager.TaskManager.run_until_idle`. A process that stays
   up uses :meth:`manager.TaskManager.start_runner`. A non-blocking source can
   supply those submissions. See :ref:`automation_traverse-manager`.

Parent classes listed by :class:`task.TaskMeta` become graph parents. Children
that pass the same parent arguments share one parent node. Each child is a
fork of that parent's context: the log target is shared, and the child keeps
its own config. A presented entity stays on the context that created it, so
config read through that entity is the parent's, not the child's. The base
:class:`task.Task` node is skipped
during execution to avoid empty log spam.
Discovery via :func:`discover.walk_tasks` yields classes with
``DISCOVER = True``. Pass ``include_on_demand=True`` to also yield classes
with ``ON_DEMAND = True``; a default suite walk leaves those out. Base
classes with both flags false stay hidden unless ``discover_all`` is set.


.. toctree::
    :maxdepth: 1

    task
    runner
    manager
    asserter
    discover
    context
    emitters/index
