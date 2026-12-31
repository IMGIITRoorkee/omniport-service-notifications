import swapper
from django.db import migrations
from django_redis import get_redis_connection

PERSON_KEY = 'notifications:push_endpoint:person'  # hash of field to token
OWNER_KEY = 'notifications:push_endpoint:token'  # "person id|field"


def copy_devices(apps, schema_editor):
    """
    Copy the tokens out of Redis, which is left as it was. Older versions of
    the clients only register at login, so they would not come back by
    themselves.
    """

    PushDevice = apps.get_model('notifications', 'PushDevice')
    Person = apps.get_model(swapper.get_model_name('kernel', 'Person'))
    client = get_redis_connection('communication')

    holders = {}
    for key in client.scan_iter(match=f'{PERSON_KEY}:*'):
        person_id = int(key.decode().rsplit(':', 1)[1])
        for field, token in client.hgetall(key).items():
            holders.setdefault(token.decode(), []).append(
                (person_id, field.decode())
            )

    people = set(Person.objects.values_list('id', flat=True))
    devices = []
    for token, entries in holders.items():
        owner = client.get(f'{OWNER_KEY}:{token}')
        if owner is not None:
            person_id, field = owner.decode().split('|', 1)
            entries = [(int(person_id), field)]

        # Without an owner on record, a phone that changed hands could belong
        # to any of its people, and a guess could show one the pushes of another
        if len({person_id for person_id, _ in entries}) > 1:
            continue

        person_id, field = entries[-1]
        if person_id in people:
            devices.append(PushDevice(
                person_id=person_id, client_identifier=field, token=token
            ))

    PushDevice.objects.bulk_create(devices, ignore_conflicts=True)


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0004_pushdevice'),
    ]

    operations = [
        migrations.RunPython(copy_devices, migrations.RunPython.noop),
    ]
