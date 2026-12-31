import django.db.models.deletion
import swapper
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        swapper.dependency('kernel', 'Person'),
        ('notifications', '0003_notification_data'),
    ]

    operations = [
        migrations.CreateModel(
            name='PushDevice',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('datetime_created', models.DateTimeField(auto_now_add=True)),
                ('datetime_modified', models.DateTimeField(auto_now=True)),
                ('client_identifier', models.CharField(help_text='Identifies the installation, also when its token changes', max_length=1024)),
                ('token', models.CharField(max_length=1024, unique=True)),
                ('app', models.CharField(blank=True, help_text='The only app whose notifications it gets, or blank for all', max_length=63)),
                ('person', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='push_devices', to=swapper.get_model_name('kernel', 'Person'))),
            ],
            options={
                'unique_together': {('person', 'client_identifier')},
            },
        ),
    ]
