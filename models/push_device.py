import swapper
from django.db import models

from formula_one.models.base import Model


class PushDevice(Model):
    """
    This model stores a phone or browser that a person's notifications are
    pushed to, modified every time it registers itself again
    """

    person = models.ForeignKey(
        to=swapper.get_model_name('kernel', 'Person'),
        related_name='push_devices',
        on_delete=models.CASCADE,
    )
    client_identifier = models.CharField(
        help_text='Identifies the installation, also when its token changes',
        max_length=1024,
    )
    token = models.CharField(
        max_length=1024,
        unique=True,
    )
    app = models.CharField(
        help_text='The only app whose notifications it gets, or blank for all',
        max_length=63,
        blank=True,
    )

    class Meta:
        unique_together = ('person', 'client_identifier')

    def __str__(self):
        return f'{self.person_id} : {self.app or "all apps"}'
