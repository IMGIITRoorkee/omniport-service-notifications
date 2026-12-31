"""
Load the service's modules without a Django project

The service imports the categories service, the kernel's Person model, a
celery app and a Redis connection, none of which exist outside a running
omniport. This module puts small stand-ins for those in sys.modules and loads
the real modules of this service on top of them. firebase_admin is the real
library, with its network calls patched by the tests, and push devices are
kept in a real database, in memory.
"""

import fnmatch
import functools
import importlib
import importlib.machinery
import logging
import pathlib
import sys
import types

import django
import django.apps
import django.conf
from django.db import connection, models

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The failures that the tests cause on purpose are logged with tracebacks
logging.getLogger('notifications').addHandler(logging.NullHandler())
logging.getLogger('notifications').propagate = False


class FakeRedis:
    """
    The subset of a Redis client that the service uses, storing bytes the way
    Redis returns them
    """

    def __init__(self):
        self.data = {}

    @staticmethod
    def _bytes(value):
        return value if isinstance(value, bytes) else str(value).encode()

    def flushall(self):
        self.data.clear()

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = self._bytes(value)
        return True

    def delete(self, *keys):
        return sum(self.data.pop(key, None) is not None for key in keys)

    def hset(self, key, field, value):
        hash_ = self.data.setdefault(key, {})
        is_new = self._bytes(field) not in hash_
        hash_[self._bytes(field)] = self._bytes(value)
        return int(is_new)

    def hget(self, key, field):
        return self.data.get(key, {}).get(self._bytes(field))

    def hdel(self, key, *fields):
        hash_ = self.data.get(key, {})
        removed = sum(
            hash_.pop(self._bytes(field), None) is not None
            for field in fields
        )
        if key in self.data and not hash_:
            del self.data[key]
        return removed

    def hgetall(self, key):
        key = key.decode() if isinstance(key, bytes) else key
        return dict(self.data.get(key, {}))

    def lpush(self, key, *values):
        list_ = self.data.setdefault(key, [])
        for value in values:
            list_.insert(0, self._bytes(value))
        return len(list_)

    def llen(self, key):
        return len(self.data.get(key, []))

    def lrange(self, key, start, end):
        return self.data.get(key, [])[start:None if end == -1 else end + 1]

    def lrem(self, key, count, value):
        kept = [v for v in self.data.get(key, []) if v != self._bytes(value)]
        removed = self.llen(key) - len(kept)
        self.data[key] = kept
        return removed

    def scan_iter(self, match='*'):
        for key in list(self.data):
            if fnmatch.fnmatchcase(key, match):
                yield key.encode()

    def pipeline(self, transaction=True):
        return FakePipeline(self)


class FakePipeline:
    """
    Queue calls and run them in order on execute, as a Redis pipeline does
    """

    def __init__(self, client):
        self.client = client
        self.calls = []

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return self
        return queue

    def execute(self):
        results = [
            getattr(self.client, name)(*args, **kwargs)
            for name, args, kwargs in self.calls
        ]
        self.calls = []
        return results


redis = FakeRedis()


class Category:
    def __init__(self, slug, meta=None, name='Category'):
        self.slug = slug
        self.meta = meta
        self.name = name

    @property
    def app(self):
        return Category(self.slug.split('__')[0])


# The ids of the people who follow each category, as Redis returns them
followers = {}


class Roots:
    """
    The root Category rows, which are the apps and services
    """

    rows = []

    def root_nodes(self):
        return RootQuerySet(self.rows)

    def filter(self, slug, parent):
        return RootQuerySet(self.rows).filter(slug)


class RootQuerySet(list):
    def filter(self, slug):
        return RootQuerySet(root for root in self if root.slug == slug)

    def exists(self):
        return bool(self)


class SubscriptionTreeSerializer:
    """
    Record what the view asks the categories service to serialize
    """

    def __init__(self, instance, many=False, context=None):
        self.data = [
            {'slug': root.slug, 'context': context} for root in instance
        ]


class Notifications:
    """
    The Notification rows by id
    """

    rows = {}

    class DoesNotExist(Exception):
        pass

    def get(self, id):
        try:
            return self.rows[id]
        except KeyError:
            raise self.DoesNotExist

    def filter(self, id):
        return NotificationRow(self.rows[id])


class NotificationRow:
    def __init__(self, row):
        self.row = row

    def update(self, **changes):
        for field, value in changes.items():
            if isinstance(value, models.expressions.CombinedExpression):
                value = getattr(self.row, field) + value.rhs.value
            setattr(self.row, field, value)


def _module(name, path=None, **attributes):
    module = types.ModuleType(name)
    # Django looks for the models of an app through the spec
    module.__spec__ = importlib.machinery.ModuleSpec(name, None)
    if path is not None:
        module.__path__ = [str(path)]
    module.__dict__.update(attributes)
    sys.modules[name] = module
    return module


class Retry(Exception):
    """
    Raised by a task to be run again, with the arguments in `args`
    """


# The arguments that each task asked to be run again with
retries = []

# The seconds that every task put on the queue waits there, if any
waits = []

# What the running task can see of itself
request = types.SimpleNamespace(retries=0)


def _retry(args, countdown):
    waits.append(countdown)
    return Retry(*args)


def _task(bind=False, max_retries=3, **kwargs):
    def decorate(function):
        task = functools.partial(
            function, types.SimpleNamespace(retry=_retry, request=request)
        ) if bind else functools.partial(function)

        def apply_async(args, countdown=None):
            waits.append(countdown)
            try:
                return task(*args)
            except Retry as retry:
                retries.append(retry.args)

        task.apply_async = apply_async
        task.delay = lambda *args: apply_async(args)
        task.max_retries = max_retries
        return task
    return decorate


_module('django_redis', get_redis_connection=lambda name: redis)
_module(
    'swapper',
    load_model=lambda app, model: type(model, (), {}),
    get_model_name=lambda app, model: f'{app}.{model}',
    dependency=lambda app, model: (app, '__first__'),
)
_module('omniport')
_module('omniport.celery', celery_app=types.SimpleNamespace(
    task=_task,
    control=types.SimpleNamespace(add_consumer=lambda *args, **kwargs: None),
))
_module('categories', path=ROOT / 'tests' / 'categories')
_module(
    'categories.models',
    UserSubscription=None,
    Category=types.SimpleNamespace(objects=Roots()),
)
_module('categories.utils')
_module('categories.utils.get_subscription', GetSubscription=None)
_module('rest_framework')
_module(
    'rest_framework.status',
    HTTP_201_CREATED=201,
    HTTP_400_BAD_REQUEST=400,
    HTTP_500_INTERNAL_SERVER_ERROR=500,
)
_module('rest_framework.permissions', IsAuthenticated=object)
_module('rest_framework.response', Response=lambda data=None, status=200: (
    types.SimpleNamespace(data=data, status_code=status)
))
_module('rest_framework.views', APIView=object)
_module('categories.redisdb', Subscription=types.SimpleNamespace(
    fetch_people=lambda category_slug, action: followers[category_slug],
))


class ModelSerializer:
    """
    Serialize the fields that the notification serializer reads back, the way
    the real nested category serializer would
    """

    def __init__(self, instance=None, context=None, **kwargs):
        self.instance = instance
        self.context = context or {}

    def to_representation(self, instance):
        return {
            'id': instance.id,
            'template': instance.template,
            'category': {
                'name': instance.category.name,
                'slug': instance.category.slug,
            },
            'data': instance.data,
        }


_module('formula_one')
_module('formula_one.models')
_module('formula_one.serializers')
_module('formula_one.serializers.base', ModelSerializer=ModelSerializer)
_module(
    'categories.serializers',
    CategorySerializer=ModelSerializer,
    SubscriptionTreeSerializer=SubscriptionTreeSerializer,
)

# The package itself is the repository, loaded under the name it has in
# omniport. The FCM package is replaced because its __init__ reads the
# service account certificate, and the views package because its __init__
# loads every view.
_module('notifications', path=ROOT)
notification_models = _module(
    'notifications.models',
    path=ROOT / 'models',
    Notification=type('Notification', (), {
        'objects': Notifications(),
        'DoesNotExist': Notifications.DoesNotExist,
    }),
)

django.conf.settings.configure(
    STATIC_URL='/static/',
    DATABASES={'default': {
        'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:',
    }},
    DEFAULT_AUTO_FIELD='django.db.models.AutoField',
    INSTALLED_APPS=[
        django.apps.AppConfig('kernel', _module('kernel', path=ROOT / 'tests')),
        django.apps.AppConfig('categories', sys.modules['categories']),
        django.apps.AppConfig('notifications', sys.modules['notifications']),
    ],
    USE_TZ=True,
)
django.setup()


class TimestampedModel(models.Model):
    datetime_created = models.DateTimeField(auto_now_add=True)
    datetime_modified = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Person(models.Model):
    class Meta:
        app_label = 'kernel'


_module('formula_one.models.base', Model=TimestampedModel)
PushDevice = importlib.import_module(
    'notifications.models.push_device'
).PushDevice
notification_models.PushDevice = PushDevice
# Only registered with Django, for the migrations test
importlib.import_module('notifications.models.notification')

with connection.schema_editor() as editor:
    editor.create_model(Person)
    editor.create_model(PushDevice)

fcm_package = _module('notifications.utils.fcm', path=ROOT / 'utils' / 'fcm')
_module('notifications.views', path=ROOT / 'views')

fcm = importlib.import_module('notifications.utils.fcm.fcm')
for name in (
        'DEAD_TOKEN_ERRORS', 'RETRY_ERRORS', 'fcm_push_multicast',
        'fcm_validate', 'retry_delay',
):
    setattr(fcm_package, name, getattr(fcm, name))

push_devices = importlib.import_module('notifications.utils.push_devices')
copy_push_devices = importlib.import_module(
    'notifications.migrations.0005_copy_push_devices'
)
tasks = importlib.import_module('notifications.tasks.fcm')
actions = importlib.import_module('notifications.actions')
prune = importlib.import_module(
    'notifications.management.commands.prunepushendpoints'
)
serializers = importlib.import_module('notifications.serializers.notification')
subscription_view = importlib.import_module('notifications.views.subscription')


def devices(person_id):
    """
    Return the person's tokens by client identifier
    """

    return dict(PushDevice.objects.filter(
        person_id=person_id
    ).values_list('client_identifier', 'token'))


def notification(id, data=None, category=None):
    """
    Store and return a notification that a task can load
    """

    row = types.SimpleNamespace(
        id=id,
        template='Body',
        data=data,
        category=category or Category('placement_and_internship__results__pla'),
        android_onclick_activity='',
        web_onclick_url='https://channeli.in/',
        devices_targeted=0,
        devices_sent=0,
    )
    row.category.app_config = types.SimpleNamespace(
        assets=types.SimpleNamespace(logo='logo.svg'),
        base_urls=types.SimpleNamespace(static='placement/'),
    )
    Notifications.rows[id] = row
    return row


def reset():
    redis.flushall()
    retries.clear()
    waits.clear()
    request.retries = 0
    Roots.rows = []
    followers.clear()
    Person.objects.all().delete()
    Person.objects.bulk_create(Person(id=id) for id in range(1, 5))
    Notifications.rows = {}
