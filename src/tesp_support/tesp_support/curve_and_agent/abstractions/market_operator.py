# ============================================================================
# FILE: abstractions/market_operator.py
# PURPOSE: Abstract base classes for the Market Operator (MO) and the
#          DSO's inflexible load estimation engine.
#
# Contains two ABCs:
#
#     AbstractMarketOperator
#         Takes demand curves from participants, clears them into one
#         price, and gives each participant its result.
#
#     AbstractDSOLoadEstimationEngine
#         Estimates aggregate inflexible load for a feeder by combining
#         substation metering, weather-driven forecasts, network loss
#         models, and BTM solar estimates, then subtracting flexible
#         load already covered by device agent bids.
# ============================================================================

"""Abstract market operator and DSO load estimation engine."""

from abc import ABC, abstractmethod
from typing import Any, Dict, Tuple

from ..data_types import BidCurve, ClearingResult


class AbstractMarketOperator(ABC):
    """Takes demand curves, clears them into one price, and reports each participant's share."""

    @abstractmethod
    def submit_bid(self, participant_id: str, bid: BidCurve) -> None:
        """Receive (or replace) a participant's demand curve.

        Args:
            participant_id: Who is bidding.
            bid: Price-quantity demand curve, highest price first.
        """
        ...

    @abstractmethod
    def clear_market(self, start: Any) -> ClearingResult:
        """Clear the current bids for the interval that begins at ``start``.

        Returns:
            ``ClearingResult`` with the market price and the total cleared quantity.
        """
        ...

    @abstractmethod
    def propagate_results(self) -> Dict[str, ClearingResult]:
        """Each participant's result from the last clearing.

        Returns:
            Dictionary mapping participant_id to its ``ClearingResult``.
        """
        ...


class AbstractDSOLoadEstimationEngine(ABC):
    """Abstract base for the DSO's inflexible load estimation.

    Estimates aggregate inflexible load for a feeder or pricing zone by
    combining substation metering, weather-driven load forecasts, network
    loss models, and BTM solar generation estimates, then subtracting
    the flexible load covered by device agent bids.
    """

    @abstractmethod
    def estimate_inflexible_load(
        self,
        interval: Tuple[float, float],
        total_load_forecast: float,
        flexible_committed: float,
        btm_solar_forecast: float,
        loss_factor: float,
    ) -> Any:
        """Compute the inflexible load bid for a market interval.

        Args:
            interval: Time interval.
            total_load_forecast: Forecasted total feeder load (kW).
                EXTERNAL: From substation metering + forecast model.
            flexible_committed: Sum of agent flexible commitments (kW).
                INTERNAL: From MO's aggregation of agent bids/clears.
            btm_solar_forecast: Aggregate BTM solar generation (kW).
                EXTERNAL: From solar forecast model.
            loss_factor: Distribution loss factor (fraction).
                EXTERNAL: From network loss model.

        Returns:
            Inflexible load bid (concrete type is ``DSOInflexibleLoadBid``).
        """
        ...

    @abstractmethod
    def update_with_metering(
        self,
        substation_load_actual: float,
        flexible_actual: float,
        timestamp: float,
    ) -> None:
        """Update the model with real-time metering data.

        Args:
            substation_load_actual: Measured total feeder load (kW).
                EXTERNAL: From substation SCADA.
            flexible_actual: Sum of actual device agent power (kW).
                INTERNAL: From MO metering.
            timestamp: Measurement time.
        """
        ...
