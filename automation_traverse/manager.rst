.. _automation_traverse-manager:

=======
manager
=======

.. automodule:: automation_traverse.manager

.. note::

   :meth:`TaskManager.queue_task` places the task on :attr:`TaskManager.queue`
   and returns a :class:`TaskTracker`. :meth:`TaskManager.run_until_idle` runs
   that queue, including tasks submitted while a node is running, and returns
   when the graph is idle. :meth:`TaskManager.start_runner` keeps admitting
   tasks until it is cancelled, and can poll a non-blocking source while
   idle. Finished nodes are removed with
   :meth:`RunnerGraph.clean_graph`. :meth:`TaskManager.prune_tasks` drops
   each removed task from the emitters on the
   :class:`~automation_traverse.runner.RunOptions` the manager ran with.

Usage
=====

Submit a task with :meth:`TaskManager.queue_task`. For a finite batch, await
:meth:`TaskManager.run_until_idle`. When that call returns, every submission
from the batch has finished: follow-up tasks queued from ``run`` are included.
:attr:`TaskTracker.task` then carries
:attr:`~automation_traverse.task.Task.status`, ``error``, and ``error_text``.
Awaiting the tracker waits on the same completion as :attr:`TaskTracker.done`.

Pass inputs the task needs to its constructor. For example, the
``StoreEntry`` task below reads ``self.args["url"]`` in ``run``. The page
number is for the caller, so the index task passes it to
:meth:`TaskManager.queue_task` as ``meta``. The manager keeps that value on
:attr:`TaskTracker.meta` for ``on_done`` and never passes it to ``run``.

The manager ignores the return value of ``run``. To get a result in
``on_done``, check ``tracker.task.status`` first. There are two ways to
pass a result back.

* Call :meth:`~automation_traverse.task.Task.log_response` for each dict
  the emitters should receive. :attr:`TaskTracker.response` lists those
  dicts in call order.
* For a result only the caller needs, set an attribute on the task in
  ``run``. Read it from ``tracker.task``, the instance that finished. For
  example, ``IndexCatalog`` saves the store trackers in ``self.entries``.

:meth:`TaskManager.run_until_idle` and :meth:`TaskManager.start_runner` copy
the options they are given and leave that object unchanged. The copy calls
the caller's ``between_tasks`` hook, if one was set, and then
:meth:`TaskManager.between_tasks`. When a node finishes, every task already
on :attr:`TaskManager.queue` is added to the graph before the next node
runs. A task submits that follow-up work by calling
:meth:`TaskManager.queue_task` from ``run``, and a caller's hook can queue
work the same way. Each submission is its own run, including a second
submission of the same class and arguments. Children that pass the same
parent arguments share one parent, whatever order those keys were written
in. Each child logs through that parent's context and keeps its
own config. Config read through a presented entity is the parent's.
:ref:`automation_traverse-shared-session` shows a session parent that
opens that shared resource once and lets each child run on it.

A process that must accept later submissions keeps one :class:`TaskManager`
and runs :meth:`TaskManager.start_runner` until the process cancels it.
:attr:`TaskManager.trackers` holds only submissions that are queued or
running. The :class:`TaskTracker` returned by :meth:`TaskManager.queue_task`
stays usable after that submission is removed.

:meth:`TaskManager.run_until_idle` and :meth:`TaskManager.start_runner` run
the graph on a worker thread, so other coroutines on the same event loop
keep running while a task is in progress. Await the tracker from that loop.
:attr:`TaskTracker.done` stays an :class:`asyncio.Event` and is set on that loop.
:attr:`TaskManager.queue` is a :class:`queue.Queue` shared with that worker.

Pass ``on_done`` as a keyword to :class:`TaskManager` to act on each
submission as it finishes. :meth:`TaskManager.prune_tasks` calls that
function with the :class:`TaskTracker` after marking it done and
removing it from :attr:`TaskManager.trackers`. :attr:`TaskTracker.done`
is set and :attr:`TaskTracker.task` already has its status.
:attr:`TaskTracker.meta` and :attr:`TaskTracker.response` are set.
The object :meth:`TaskManager.queue_task` returned stays usable. The call is
synchronous and runs on the thread that is pruning. During
:meth:`TaskManager.run_until_idle` and :meth:`TaskManager.start_runner`
that thread is the worker running the graph, not the event loop, so the
callback cannot assume it is on the loop. If a callback raises, the
others in that prune still run. After they finish, one exception is
re-raised. Several are raised together as an ``ExceptionGroup`` on
Python 3.11 and newer. On Python 3.10 the first is re-raised and the
others are logged. Every submission that prune removed is still marked
done. Each callback drops its tracker again in a ``finally``. A
callback that queues the same task again keeps that new submission.

``source`` is any callable. It must not block. Each call returns the
``(task, meta)`` pairs that are ready now, often none. The manager
queues each pair with :meth:`TaskManager.queue_task`. An exception
from the source is logged and that poll is treated as empty. Pairs
already queued before the exception stay queued, and the runner calls
the source again on the next poll. :meth:`TaskManager.between_tasks`
calls the source and queues those pairs before it admits
:attr:`TaskManager.queue`. While the graph is empty,
:meth:`TaskManager.start_runner` calls the source every ``idle_poll``
seconds. The default is one second, and the value must be greater than
zero. :meth:`TaskManager.queue_task` still submits work from inside the
process and wakes that wait. :meth:`TaskManager.run_until_idle` does
not poll the source when the graph is idle. It returns. While that run
still has work, ``between_tasks`` still pulls from the source.

:meth:`~automation_traverse.runner.RunnerNode.reset` replaces a task
with a clone that has its own response list. Prune points
:attr:`TaskTracker.task` at the instance that finished, so
:attr:`TaskTracker.response` and the status come from that run.
:meth:`TaskManager.between_tasks` removes a finished node before the
runner's rerun loop, so ``rerun_failures`` does not replay a submission
this manager has already pruned.

The worker below indexes a catalog. The index task submits one store task per
page, with the page number as ``meta``. The caller waits until the index
task and those store tasks have finished, then reads each store task's
response from its tracker. As each task finishes, the callback prints the
number of entries queued or the page and URL stored.

.. code-block:: python

   import asyncio

   from automation_traverse.emitters.terminal import TerminalEmitter
   from automation_traverse.manager import TaskManager, TaskTracker
   from automation_traverse.runner import RunOptions
   from automation_traverse.task import RUN_SUCCESS, Task


   class StoreEntry(Task):
       """Persist one catalog entry."""

       DISCOVER = True
       ARGUMENTS = {"url": "", "published": ""}

       def run(self) -> None:
           self.log_response({"url": self.args["url"], "stored": True})


   class IndexCatalog(Task):
       """Walk catalog pages and submit one store task per page."""

       DISCOVER = True
       ARGUMENTS = {"page_limit": 1}

       def run(self) -> None:
           self.entries = []
           for page in range(self.args["page_limit"]):
               self.entries.append(
                   manager.queue_task(
                       StoreEntry(
                           {
                               "url": f"https://example.com/items/{page}",
                               "published": "2026-01-01",
                           }
                       ),
                       meta={"page": page},
                   )
               )
           self.log_response({"pages": self.args["page_limit"]})


   def on_done(tracker: TaskTracker) -> None:
       if tracker.task.status != RUN_SUCCESS:
           return
       if isinstance(tracker.task, IndexCatalog):
           print("Entries queued:", len(tracker.task.entries))
       elif isinstance(tracker.task, StoreEntry):
           print("Stored page", tracker.meta["page"], tracker.response[0]["url"])


   manager = TaskManager(on_done=on_done)


   async def main() -> None:
       opts = RunOptions(emitters=[TerminalEmitter(use_color=False)])
       tracker = manager.queue_task(IndexCatalog({"page_limit": 2}))
       await manager.run_until_idle(opts)
       if tracker.task.status != RUN_SUCCESS:
           raise RuntimeError(tracker.task.error_text)

       assert tracker.response == [{"pages": 2}]
       for entry in tracker.task.entries:
           if entry.task.status != RUN_SUCCESS:
               raise RuntimeError(entry.task.error_text)
           assert entry.response == [
               {"url": entry.task.args["url"], "stored": True}
           ]


   if __name__ == "__main__":
       asyncio.run(main())

A request that names a task by ``module.Class`` can be turned into one of
those submissions with :func:`~automation_traverse.discover.walk_tasks`. Keep
only the names the worker should accept, construct the class with the request
arguments, and queue the instance. Pass ``include_on_demand=True`` to also
yield classes marked ``ON_DEMAND``; the default walk leaves those out:

.. code-block:: python

   from automation_traverse.discover import walk_tasks

   def resolve_tasks(prefix: str) -> dict:
       found = {}
       allowed = {
           "tasks.catalog.IndexCatalog",
           "tasks.catalog.StoreEntry",
       }
       for module_path, task_name, task_cls in walk_tasks(prefix):
           key = ".".join([module_path, task_name])
           if key in allowed:
               found[key] = task_cls
       return found

   catalog = resolve_tasks("tasks")
   tracker = manager.queue_task(
       catalog["tasks.catalog.IndexCatalog"]({"page_limit": 2})
   )

:class:`~automation_traverse.runner.RunOptions` can also set
``config_filepath`` when the tasks read configuration through
:meth:`~automation_traverse.task.Task.get_config`.

Classes
=======

.. autoclass:: TaskManager
.. autoclass:: TaskTracker
