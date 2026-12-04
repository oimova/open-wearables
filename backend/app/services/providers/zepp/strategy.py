from app.config import settings
from app.services.providers.base_strategy import BaseProviderStrategy, ProviderCapabilities, ProviderCoverage
from app.services.providers.zepp.coverage import HEALTH_SCORES, SLEEP_FIELDS, TIMESERIES, WORKOUT_FIELDS
from app.services.providers.zepp.data_247 import Zepp247Data
from app.services.providers.zepp.oauth import ZeppOAuth
from app.services.providers.zepp.webhook_handler import ZeppWebhookHandler
from app.services.providers.zepp.workouts import ZeppWorkouts


class ZeppStrategy(BaseProviderStrategy):
    """Zepp (Amazfit) provider implementation (official Zepp Web API)."""

    def __init__(self):
        super().__init__()
        self.oauth = ZeppOAuth(
            user_repo=self.user_repo,
            connection_repo=self.connection_repo,
            provider_name=self.name,
            api_base_url=self.api_base_url,
        )
        self.workouts = ZeppWorkouts(
            workout_repo=self.workout_repo,
            connection_repo=self.connection_repo,
            provider_name=self.name,
            api_base_url=self.api_base_url,
            oauth=self.oauth,
        )
        self.data_247 = Zepp247Data(provider_name=self.name, api_base_url=self.api_base_url, oauth=self.oauth)
        self.webhooks = ZeppWebhookHandler(workouts=self.workouts, data_247=self.data_247)

    @property
    def name(self) -> str:
        return "zepp"

    @property
    def api_base_url(self) -> str:
        return settings.zepp_api_url

    @property
    def coverage(self) -> ProviderCoverage:
        return ProviderCoverage(
            timeseries=TIMESERIES,
            workout_fields=WORKOUT_FIELDS,
            sleep_fields=SLEEP_FIELDS,
            health_scores=HEALTH_SCORES,
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        # Push subscriptions are invite-only and carry no data: REST pull stays the baseline.
        return ProviderCapabilities(rest_pull=True, webhook_ping=True)
