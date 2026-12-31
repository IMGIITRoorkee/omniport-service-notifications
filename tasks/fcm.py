import logging
from collections import Counter

from django.db.models import F

from omniport.celery import celery_app
from categories.redisdb import Subscription
from notifications.models import Notification, PushDevice
from notifications.redisdb import UserNotification
from notifications.utils.fcm import (
    DEAD_TOKEN_ERRORS,
    RETRY_ERRORS,
    fcm_push_multicast,
)
from notifications.utils.push_devices import target_tokens
from notifications.constants import FCM_PUSH_LIMIT

logger = logging.getLogger('notifications')


def execute_users_set_push(notification, persons):
    """
    Mass push notification trigger function
    :param notification: Notification object
    :param persons: List of user ids
    :return: success/failure
    """

    # Register in database
    UserNotification.push_multiple(
        persons=persons,
        notification_id=notification.id
    )

    res = list()
    for chunk in _divide_chunks(target_tokens(notification, persons)):
        res.append(subset_push.delay(notification.id, chunk))
    return all(res)


def push_to_tokens(notification_id, tokens):
    """
    Push to the given tokens and delete the ones that FCM reports will never
    receive a push again
    :param notification_id: Notification id
    :param tokens: List of FCM tokens
    :return: the tokens that failed for now and can be sent to again
    """

    # Tasks queued by the previous version hold (person id, field, token)
    tokens = [
        token if isinstance(token, str) else token[-1] for token in tokens
    ]
    if not tokens:
        return []

    response = fcm_push_multicast(
        notification_id=notification_id,
        tokens=tokens,
    )
    if response is None:
        return tokens

    dead, unsent = list(), list()
    errors = Counter()
    for token, result in zip(tokens, response.responses):
        if result.exception is None:
            continue

        if isinstance(result.exception, DEAD_TOKEN_ERRORS):
            dead.append(token)
            continue

        # Any other error is not the token's fault: an invalid message, for
        # one, fails every token in the batch
        errors[type(result.exception).__name__] += 1
        if isinstance(result.exception, RETRY_ERRORS):
            unsent.append(token)

    if errors:
        reasons = ', '.join(
            f'{name} {count}' for name, count in sorted(errors.items())
        )
        logger.warning(
            f'Notification #{notification_id} did not reach '
            f'{sum(errors.values())} of {len(tokens)} tokens: {reasons}'
        )

    sent = len(tokens) - len(dead) - sum(errors.values())
    # Failing here would send the whole batch again
    try:
        PushDevice.objects.filter(token__in=dead).delete()
        Notification.objects.filter(id=notification_id).update(
            devices_sent=F('devices_sent') + sent
        )
    except Exception:
        logger.exception(
            f'Could not record the result of notification #{notification_id}'
        )

    return unsent


def _divide_chunks(tokens):
    for i in range(0, len(tokens), FCM_PUSH_LIMIT):
        yield tokens[i:i + FCM_PUSH_LIMIT]


celery_app.control.add_consumer('notifications', reply=True) # Create separate queue for notifications task

# Queue
@celery_app.task(queue='notifications')
def push_to_followers(notification_id):
    """
    Push a notification to everyone who follows its category
    :param notification_id: Notification id
    :return: success/failure
    """

    notification = Notification.objects.get(id=notification_id)
    persons = Subscription.fetch_people(
        category_slug=notification.category.slug,
        action='notifications',
    )
    return execute_users_set_push(notification, persons)


@celery_app.task(
    bind=True,
    queue='notifications',
    autoretry_for=(Exception,),
    max_retries=5
)
def subset_push(self, notification_id, tokens):
    """
    Batchwise pushing notifications using message-broker
    :param notification_id: Notification id
    :param tokens: List of FCM tokens less than push limit
    :return: success/failure
    """
    unsent = push_to_tokens(
        notification_id=notification_id,
        tokens=tokens,
    )
    # Only these go again, so that nobody gets the push twice
    if unsent:
        raise self.retry(args=(notification_id, unsent))

    return True
