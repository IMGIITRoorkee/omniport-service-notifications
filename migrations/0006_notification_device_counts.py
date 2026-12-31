from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0005_copy_push_devices'),
    ]

    operations = [
        migrations.AddField(
            model_name='notification',
            name='devices_targeted',
            field=models.PositiveIntegerField(default=0, editable=False, help_text='Phones and browsers of the people it was meant for'),
        ),
        migrations.AddField(
            model_name='notification',
            name='devices_sent',
            field=models.PositiveIntegerField(default=0, editable=False, help_text='How many of those Google accepted it for'),
        ),
    ]
