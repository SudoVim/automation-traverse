====================
Automation Traverse
====================

automation-traverse builds a directed graph of :class:`~automation_traverse.task.Task`
nodes and walks that graph with :class:`~automation_traverse.runner.RunnerGraph`.
Parent tasks run before their children; attributes listed in
``PRESENTED_ATTRS`` are copied from parent to child so setup work can be reused.
Logging is multiplexed through :class:`~automation_traverse.context.TraverseContext`
emitters (for example :class:`~automation_traverse.emitters.terminal.TerminalEmitter`).

This package builds on `automation-entities
<https://github.com/SudoVim/automation-entities>`_.

Quick example
=============

::

    from automation_traverse.task import Task
    from automation_traverse.runner import RunnerGraph, RunOptions
    from automation_traverse.emitters.terminal import TerminalEmitter

    class Hello(Task):
        DISCOVER = True

        def run(self):
            self.context.log_info("hello from traverse")

    RunnerGraph([Hello()]).run(RunOptions(emitters=[TerminalEmitter()]))

A process that queues tasks and waits until they finish uses
:meth:`~automation_traverse.manager.TaskManager.run_until_idle`.
:meth:`~automation_traverse.manager.TaskManager.start_runner` keeps accepting
work until it is cancelled. See :ref:`automation_traverse-manager`.

Contents
========

.. toctree::
    :maxdepth: 2

    automation_traverse/index

Indices and tables
==================

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
