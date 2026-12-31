from django.db.models.signals import post_delete
from django.dispatch import receiver

from notifications.models import PushDevice


@receiver(post_delete, sender='session_auth.SessionMap')
def forget_browser(instance, **kwargs):
    """
    Stop pushing to a browser that logged out. Browsers register under the
    key of their session.
    :param instance: SessionMap object that was deleted
    """

    PushDevice.objects.filter(client_identifier=instance.session_key).delete()
