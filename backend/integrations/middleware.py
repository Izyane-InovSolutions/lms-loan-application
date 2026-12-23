"""One reading of the configuration for each request, and for each background task (effective.one_reading).

Everything a request or a task prices, checks, offers or stores is worked out from the products and collateral rules
as they stood when it first asked for them, however many modules ask. A version approved meanwhile is seen by the
next one. The endpoints and tasks that change the configuration itself, and read it again, are left out."""
from celery.signals import task_postrun, task_prerun

from .effective import READING, one_reading

CHANGING = ("/api/v1/integrations/", "/api/v1/settings")
CHANGING_TASKS = ("los.integrations.",)  # synchronisation and the tick file versions and end overrides
_held = {}  # task id: the reading's token, from the moment the task starts until it ends


class OneReading:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(CHANGING):
            return self.get_response(request)
        with one_reading():
            return self.get_response(request)


@task_prerun.connect
def one_reading_for_each_task(task_id=None, task=None, **_):
    """A task is one operation, as a request is: a worker would otherwise read the configuration afresh each time a
    module asks. Inside a request (eager tasks), the request's reading is already there and is kept."""
    if task is None or task.name.startswith(CHANGING_TASKS) or READING.get() is not None:
        return
    _held[task_id] = READING.set({})


@task_postrun.connect
def end_of_task(task_id=None, **_):
    token = _held.pop(task_id, None)
    if token is not None:
        try:
            READING.reset(token)
        except ValueError:  # ended in another context than it began in: leave no reading behind
            READING.set(None)
