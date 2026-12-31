from django.core.exceptions import ValidationError
from django.db import transaction

from categories.models import Category
from notifications.models import Notification, PushDevice


def register_device(person_id, client_identifier, token, app=''):
    """
    Register the token of a person's phone or browser.
    Safe to call on every launch of a client.
    :param person_id: Person's db id
    :param client_identifier: Identifies the installation
    :param token: FCM token
    :param app: The only app whose notifications it gets, or blank for all
    :raises ValidationError: if a value cannot be stored
    """

    device = PushDevice(
        client_identifier=client_identifier, token=token, app=app
    )
    device.clean_fields(exclude=['person'])
    if app and not Category.objects.filter(slug=app, parent=None).exists():
        raise ValidationError(f'No app is called {app}')

    with transaction.atomic():
        # A phone that changed hands after an offline logout still has the
        # previous person's token, which must stop getting their pushes
        PushDevice.objects.filter(token=token).exclude(
            person_id=person_id, client_identifier=client_identifier
        ).delete()
        PushDevice.objects.update_or_create(
            person_id=person_id,
            client_identifier=client_identifier,
            defaults={'token': token, 'app': app},
        )


def unregister_device(person_id, client_identifier):
    """
    Forget a person's phone or browser
    :param person_id: Person's db id
    :param client_identifier: Identifies the installation
    """

    PushDevice.objects.filter(
        person_id=person_id, client_identifier=client_identifier
    ).delete()


def target_tokens(notification, persons):
    """
    List the tokens to push a notification to, and record how many there are.
    The app that it belongs to is the root of its category.
    :param notification: Notification object
    :param persons: List of person ids
    :return: list of FCM tokens
    """

    tokens = list(
        PushDevice.objects.filter(
            person_id__in=persons,
            app__in=('', notification.category.app.slug),
        ).order_by('id').values_list('token', flat=True)
    )
    Notification.objects.filter(id=notification.id).update(
        devices_targeted=len(tokens)
    )
    return tokens
