import swapper
import logging

from categories.redisdb import Subscription
from notifications.models import Notification
from notifications.tasks import (
    execute_users_set_push,
    push_to_followers,
    push_to_tokens,
    retry_countdown,
    subset_push,
)
from notifications.redisdb import UserNotification
from notifications.utils.push_devices import target_tokens

Person = swapper.load_model('kernel', 'Person')
logger = logging.getLogger('notifications')


def push_notification(
        template,
        category,
        web_onclick_url='',
        android_onclick_activity='',
        ios_onclick_action='',
        is_personalised=False,
        person=None,
        has_custom_users_target=False,
        persons=None,
        send_only_to_subscribed_users=False,
        data=None
):
    """
    Unified method to generate notification object and execute pushing
    :param template: Template string or Body string of the notification
    :param category: Category object to which the notification belongs to
    :param web_onclick_url: Onclick url for web push notification as well as at frontend
    :param android_onclick_activity: Name of android activity to open on clicking the notification
    :param ios_onclick_action: # TODO
    :param is_personalised: Flag for a personalised notification
    :param person: Person (id/instance) corresponding to the personalised notification
    :param has_custom_users_target: Flag for a notification with a custom users target
    :param persons: Custom users (person's instance/id) target
    :param send_only_to_subscribed_users: Flag for a notification only to be sent to subscribed users
    :param data: Key value pairs sent to the client along with the push
    :return: Notification object
    """

    try:
        app_base_url = category.app_config.base_urls.http
    except AttributeError:
        app_base_url = ''

    notification = Notification(
        template=template,
        category=category,
        web_onclick_url=web_onclick_url or app_base_url,
        android_onclick_activity=android_onclick_activity,
        ios_onclick_action=ios_onclick_action,
        is_personalised=is_personalised,
        has_custom_users_target=has_custom_users_target,
        data=dict(data) if data is not None else None,
    )

    # Exception handling
    if is_personalised and has_custom_users_target:
        raise ValueError(
            '\'is_personalised\' and \'has_custom_users_target\' cannot be '
            'True at the same time '
        )

    if is_personalised:
        if person is None:
            logger.error(
                f'Incorrect argument for notification #{notification.id}: '
                '\'person\' cannot be None for a personalised notification'
            )
            raise ValueError(
                '\'person\' cannot be None for a personalised notification'
            )
        else:
            if isinstance(person, Person):
                person = person.id

            _save(notification)
            UserNotification(
                person_id=person,
                notification_id=notification.id
            ).push()
            unsent, delay = push_to_tokens(
                notification_id=notification.id,
                tokens=target_tokens(notification, [person]),
            )
            if unsent:
                subset_push.apply_async(
                    (notification.id, unsent),
                    countdown=retry_countdown(delay),
                )
            logger.info(
                f'Personal notification #{notification.id} successfully sent'
            )
            return notification

    if has_custom_users_target:
        if persons is None:
            logger.error(
                'Incorrect argument for notification #{notification.id}: '
                '\'persons\' cannot be None while \'has_custom_users_target\' '
                'is True '
            )
            raise ValueError(
                '\'persons\' cannot be None while \'has_custom_users_target\' '
                'is True '
            )
        else:
            persons = [
                person.id if isinstance(person, Person)
                else person
                for person in persons
            ]

        if send_only_to_subscribed_users:
            # Get a set of all subscribed people ids
            subscribed_persons = {
                int(person_id) for person_id in
                Subscription.fetch_people(
                    category_slug=category.slug,
                    action='notifications'
                )
            }

            # Grab an intersection of the subscribed people and the complete list
            persons = list(subscribed_persons.intersection(persons))

        _save(notification)
        _ = execute_users_set_push(
            notification=notification,
            persons=persons
        )
        logger.info(
            f'Mass notification #{notification.id} successfully sent'
        )
        return notification

    _save(notification)
    push_to_followers.delay(notification.id)
    logger.info(
        f'Notification #{notification.id} queued for the followers of '
        f'{category.slug}'
    )
    return notification


def _save(notification):
    """
    Save the notification, then record its id in its data so that a client
    can tell which stored notification a push corresponds to
    :param notification: Notification object to save
    """

    notification.save()
    if notification.data is not None:
        notification.data['notificationId'] = str(notification.id)
        notification.save(update_fields=['data'])
