from configuration.utils.app_config_class import get_app_config_class

BaseConfig = get_app_config_class(__file__)


class Config(BaseConfig):

    def ready(self):
        super().ready()

        from notifications import signals
