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

    opts = RunOptions()
    opts.emitters = [TerminalEmitter()]
    RunnerGraph([Hello()]).run(opts)

A process that keeps accepting work while earlier tasks run uses
:class:`~automation_traverse.manager.TaskManager`. See
:ref:`automation_traverse-manager`.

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
