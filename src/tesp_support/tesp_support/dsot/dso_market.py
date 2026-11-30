# Copyright (c) 2017-2025 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: dso_market.py
"""DSO market agent implementation.

This module defines :class:`DSOMarket`, the middle layer of the three-level
DSO+T market hierarchy::

    wholesale (TSO / AMES)  <-->  DSOMarket  <-->  RetailMarket  <-->  DER agents

The DSO market performs the following functions for both the day-ahead (DA,
hourly, ``windowLength``-hour horizon) and real-time (RT, 5-minute) markets:

- aggregate the substation-level demand curves produced by the retail market
  into a DSO-level demand curve, converting retail prices into wholesale prices,
- perform a *trial* wholesale clearing of that demand curve against a quadratic
  wholesale-node supply curve (an internal LMP forecaster, ``P = a*Q^2 + b*Q + c``)
  to estimate the wholesale price before (or in the absence of) the actual
  wholesale market result,
- convert the trial wholesale price back into a retail price and build the
  substation supply curve that the retail market clears against, optionally
  adding a transformer-degradation (total owning cost) adder.

Price spaces:
    Retail and wholesale prices are related by a linear tariff::

        retail = wholesale * dso_retail_scaling + distribution_charge_rate

    See :meth:`DSOMarket.retail_rate` and :meth:`DSOMarket.retail_rate_inverse`.
    Demand curves arriving from the retail market are in retail price space and
    are converted to wholesale price space before trial clearing. Supply curves
    handed back to the retail market are in retail price space.

Units:
    Quantities are in kW and prices are in $/kWh unless noted otherwise. Values
    exchanged with the wholesale market over HELICS are in MW and $/MWh.

The function call order for this agent (as driven by
:func:`tesp_support.dsot.substation.inner_substation_loop`) is::

    DSOMarket(dso_dict, key)
    update_wholesale_node_curve()

    Repeats every day:
        update_wholesale_node_curve()          # after DSO_Q_max is refreshed

    Repeats every hour (DA):
        clean_bids_DA()
        curve_aggregator_DSO_DA(retail.curve_buyer_DA, Q_max)
        set_Pwclear_DA(hour_of_day, day_of_week)
        retail.curve_seller_DA = substation_supply_curve_DA(retail)

        Repeats every 5 min (RT):
            clean_bids_RT()
            curve_aggregator_DSO_RT(retail.curve_buyer_RT, Q_max)
            set_Pwclear_RT(hour_of_day, day_of_week, lmp)
            retail.curve_seller_RT = substation_supply_curve_RT(retail)

The ``set_*`` methods (``set_total_load``, ``set_lmp_rt``, ``set_cleared_q_da``,
...) are HELICS subscription callbacks that the substation loop registers in its
topic map; they may be called at any time step.
"""

#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Note: the doc-strings in this file were either written in full or modified by
# an AI-assistant trained on the TESP codebase, and specifically this file. 
#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

import json
import math
from copy import deepcopy

import numpy as np

from ..api.helpers import log
from ..api.parse_helpers import parse_kw
from ..api.schedule_client import DataClient
from ..dsot.helpers_dsot import Curve, MarketClearingType, get_intersect


class DSOMarket:
    """DSO-side market model for DSOT co-simulation.

    The class maintains real-time (RT) and day-ahead (DA) bid/curve state, performs
    wholesale trial clearing, and produces retail-facing supply curves for substations.

    Args:
        dso_dict (dict): DSO configuration (limits, coefficients, scaling, and runtime options).
        key (str): DSO market agent identifier.

    Attributes:
        name (str): name of the DSO agent
        dso_bus (int): transmission bus number the DSO is attached to (used in HELICS topic names)
        rate (str): retail rate structure; when ``'TOU'`` the trial clearing uses the
            time-of-use price from the schedule server instead of the quadratic supply curve
        price_cap (float): the maximum price that is allowed in the market, in $/kWh
        num_samples (int): the number of sampling points, describes how precisely the curve is sampled
        windowLength (int): length of the planning horizon for the DA market, in hours
        DSO_Q_max (float): maximum limit of the DSO load capacity, in kW. Defines the
            quantity range of the wholesale node supply curves; it is refreshed daily by the
            substation loop and grows automatically if a demand curve exceeds it.
        transformer_degradation (bool): flag variable, equals to 1 when transformer degradation effect is taken into account
        distribution_charge_rate (float): fixed distribution adder in the retail tariff, in $/kWh
        scale (float): multiplicative scaling between wholesale and retail energy price
            (``dso_retail_scaling``)
        curve_a (array): 7x24 array of second order coefficients for the wholesale node curve,
            indexed by [day_of_week][hour_of_day]
        curve_b (array): 7x24 array of first order coefficients of the wholesale node curve,
            indexed by [day_of_week][hour_of_day]
        curve_c (array): 7x24 array of intercepts of the wholesale node curve,
            indexed by [day_of_week][hour_of_day]
        curve_ws_node (dict): dictionary of sampled wholesale node supply curves,
            indexed by [day_of_week][hour_of_day]
        Pwclear_RT (float): cleared wholesale price by real-time wholesale node trial clearing, in $/kWh
        Pwclear_DA (list): list of cleared wholesale price by day-ahead wholesale node trial clearing, in $/kWh, indexed by hour
        trial_cleared_quantity_RT (float): trial cleared quantity by real-time wholesale node trial clearing, in kW
        trial_cleared_quantity_DA (list): trial cleared quantity by day-ahead wholesale node trial clearing, in kW
        curve_DSO_RT (Curve): aggregated demand curve at DSO level from real-time retail market
            (wholesale price space)
        curve_DSO_DA (dict): dictionary of aggregated demand curves at DSO level from day-ahead retail market,
            indexed by hour of the DA window (wholesale price space)
        trial_clear_type_RT (int): trial cleared type of real-time wholesale node trial clearing
        trial_clear_type_DA (list): trial cleared type of day-ahead wholesale node trial clearing, indexed by hour
        default_lmp (float): last RT trial-cleared price, used by the substation loop as the
            fallback LMP when no wholesale (AMES) result is available, in $/kWh
        lmp_rt (list): latest RT LMP received from the wholesale market, in $/MWh
        lmp_da (list): latest DA LMPs received from the wholesale market, in $/MWh
        cleared_q_rt (float): latest RT quantity cleared by the wholesale market, in MW
        cleared_q_da (list): latest DA quantities cleared by the wholesale market, in MW
        active_power_rt (float): RT active power attributed to the DSO after wholesale
            clearing, in kW. Set by the substation loop, not by this class.
        total_load (float): latest measured substation load from GridLAB-D (or reference load), in kW
        ind_load (float): latest industrial load, in kW
        ind_load_da (np.ndarray): DA industrial load forecast, in kW
        ref_load_da (list): DA reference (base case) load forecast, in MW
        Feqa_T (list): transformer equivalent aging factor per hour for each sampled loading
            point, populated by :meth:`generate_TOC`
        dollarsPerKW (list): transformer owning-cost adder for each supply curve sample, in $/kWh,
            populated by :meth:`supply_curve`
        hour_of_day (int): current hour of the day
        day_of_week (int): current day of the week
        num_of_customers (int): total number of customers served by the DSO
        customer_count_mix_residential (float): Residential percentage of the total customer count mix
        number_of_gld_homes (int): Total number of GLD homes for the DSO. Together with the
            two attributes above this sets the factor used to scale GLD-level bids to the full DSO.
        gproxy: schedule-server proxy used to read TOU prices
        current_time (datetime): current simulation time, set by the substation loop
    """

    def __init__(self, dso_dict, key):
        """ Initialize the DSO market model state.

        This constructor sets up the data structures used for:
            - bid intake and cleaning for day-ahead (DA) and real-time (RT) horizons,
            - aggregation of participant demand curves at the DSO level,
            - mapping between wholesale node prices/quantities and retail-facing signals,
            - storage of cleared quantities, prices, and reference load traces.

        The object is intended to be stepped by the DSOT substation/market loop,
        where DA and RT clearing are performed repeatedly as new forecasts and bids
        arrive.

        Notes:
            This class implements the operational market-clearing mechanics. It does
            not execute simulation orchestration by itself.

        Args:
            dso_dict (dict): DSO configuration dictionary (limits, pricing, curve options,
                customer mix, and runtime settings).
            key (str): DSO agent name/identifier.
        """
        self.active_power_rt = None
        self.name = key
        self.dso_bus = dso_dict['bus']
        self.rate = ""
        if "rate" in dso_dict:
            self.rate = dso_dict["rate"]
        self.DSO_Q_max = dso_dict['DSO_Q_max']
        # The hard-coded wholesale curve coefficients below were fitted for a ~70 GW (70.0e6 kW)
        # system; this factor rescales them so the curve spans this DSO's capacity instead.
        Q_max_scale = (70.0e6 / self.DSO_Q_max)

        # Wholesale node supply curve P = a*Q^2 + b*Q + c (7 days x 24 hours of coefficients).
        # If 'quadratic' is true use the coefficients from the configuration dictionary,
        # otherwise (or if they are missing) fall back to the hard-coded ERCOT 2016 fit.
        quadratic = dso_dict['quadratic']
        if quadratic:
            try:
                self.curve_a = np.asarray(dso_dict['curve_a'])  # * Q_max_scale * Q_max_scale
                self.curve_b = np.asarray(dso_dict['curve_b'])  # * Q_max_scale
                self.curve_c = np.asarray(dso_dict['curve_c'])
            except Exception:
                quadratic = False

        if not quadratic:
            # wholesale node curve coefficients obtained from ERCOT 2016 Price and Load data
            # (rows 0-4 are Monday-Friday, rows 5-6 are Saturday-Sunday, matching datetime.weekday())
            curve_c_weekday = np.full((5, 24), 0.024)
            curve_b_weekday = np.full((5, 24), -4.94365 * 1e-10 * Q_max_scale)
            curve_a_weekday = np.full((5, 24), 1.68315 * 1e-17 * Q_max_scale * Q_max_scale)
            curve_c_weekend = np.full((2, 24), 0.024)
            curve_b_weekend = np.full((2, 24), -3.994630 * 1e-10 * Q_max_scale)
            curve_a_weekend = np.full((2, 24), 1.67717 * 1e-17 * Q_max_scale * Q_max_scale)
            self.curve_a = np.concatenate((curve_a_weekday, curve_a_weekend), axis=0)
            self.curve_b = np.concatenate((curve_b_weekday, curve_b_weekend), axis=0)
            self.curve_c = np.concatenate((curve_c_weekday, curve_c_weekend), axis=0)
            print('Utilizing hard coded quadratic curves')
        # Legacy coefficient sets kept for reference (from earlier test systems)
        # old coefficients
        # self.curve_a = np.full((7, 24), 0.00000007)  # 0.0000003 for v1
        # self.curve_b = np.full((7, 24), 0.00002)    # 0.000002 for v1
        # self.curve_c = np.full((7, 24), 0.0)

        # ------for agent-slim case (DSO_2: Qmax=3600)----------
        # self.curve_a = np.full((7, 24), 0.00000007)  # 0.0000003 for v1
        # self.curve_b = np.full((7, 24), 0.00002)    # 0.000002 for v1
        # self.curve_c = np.full((7, 24), 0.0)

        # #-------for revised-slim case (DSO_3: Qmax= 12000)-----------
        # self.curve_a = np.full((7, 24), 6.9) * 1e-9
        # self.curve_b = np.full((7, 24), 2) * 1e-10
        # self.curve_c = np.full((7, 24), 0.0)

        # Loading the dso agent configuration
        self.windowLength = dso_dict['windowLength']
        self.price_cap = dso_dict['pricecap']
        self.num_samples = dso_dict['num_samples']
        self.DSO_Q_max = dso_dict['DSO_Q_max']
        self.transformer_degradation = dso_dict['transformer_degradation']
        # Trial (internal LMP forecaster) clearing results
        self.Pwclear_RT = 0.0
        self.Pwclear_DA = [0.0] * self.windowLength
        self.trial_cleared_quantity_RT = 0.0
        self.trial_cleared_quantity_DA = [0.0] * self.windowLength
        # Wholesale market (TSO/AMES) results and load inputs, filled by the HELICS set_* callbacks
        self.lmp_rt = None
        self.lmp_da = None
        self.ref_load_da = None
        self.ind_load = None
        self.ind_load_da = None
        self.cleared_q_da = [0.0] * self.windowLength
        self.cleared_q_rt = 0.0
        # Aggregated DSO demand curves and sampled wholesale node supply curves
        self.curve_DSO_RT = None
        self.curve_DSO_DA = {}
        self.curve_ws_node = {}
        self.trial_clear_type_RT = None
        self.trial_clear_type_DA = [None] * self.windowLength
        self.default_lmp = 0.0
        # Retail tariff: retail = wholesale * scale + distribution_charge_rate
        self.distribution_charge_rate = dso_dict['distribution_charge_rate']
        self.scale = dso_dict['dso_retail_scaling']
        self.dollarsPerKW = None

        self.hour_of_day = 0
        self.day_of_week = 0

        self.total_load = 0
        self.Feqa_T = [0.0]

        # Customer counts used by the substation loop to scale GLD-level bids up to the full DSO
        self.num_of_customers = dso_dict['number_of_customers']
        self.customer_count_mix_residential = dso_dict['RCI_customer_count_mix']['residential']
        self.number_of_gld_homes = dso_dict['number_of_gld_homes']

        self.last_unresponsive_load = 0.0
        self.last_bid_c2 = 0.0
        self.last_bid_c1 = 0.0
        self.last_bid_c0 = 0.0
        # schedule server proxy, used to read TOU prices when rate == 'TOU'
        self.gproxy = DataClient(dso_dict['serverPort']).proxy
        self.current_time = None

    def update_wholesale_node_curve(self):
        """Rebuild wholesale-node supply curves from current quadratic coefficients.

        For each day-of-week and hour-of-day, samples ``P = a*Q^2 + b*Q + c`` at
        ``num_samples`` evenly spaced quantities from 0 to ``DSO_Q_max`` and stores
        the result in ``curve_ws_node[day][hour]``.

        Must be called again whenever ``DSO_Q_max`` changes so that the supply
        curves cover the full demand range; :meth:`curve_aggregator_DSO_RT` and
        :meth:`curve_aggregator_DSO_DA` do this automatically when a demand curve
        exceeds the current limit.
        """
        # Update the wholesale node curves according to the most updated curve coefficients
        for day in range(7):
            self.curve_ws_node[day] = {}
            for hour in range(24):
                self.curve_ws_node[day][hour] = Curve(self.price_cap, self.num_samples)
                self.curve_ws_node[day][hour].quantities = np.linspace(0, self.DSO_Q_max, self.num_samples)
                self.curve_ws_node[day][hour].prices = \
                    np.array([self.curve_a[day][hour] * quantity * quantity +
                              self.curve_b[day][hour] * quantity + self.curve_c[day][hour]
                              for quantity in self.curve_ws_node[day][hour].quantities.tolist()])

    def clean_bids_RT(self):
        """ Initialize the real-time wholesale node trial clearing by
        resetting RT clearing state and initializing an empty aggregated RT 
        demand curve."""

        self.Pwclear_RT = 0.0
        self.trial_cleared_quantity_RT = 0.0
        self.curve_DSO_RT = None
        self.trial_clear_type_RT = None
        self.curve_DSO_RT = Curve(self.price_cap, self.num_samples)

    def clean_bids_DA(self):
        """ Initialize the day-ahead wholesale node trial clearing by 
        resetting DA clearing state and initializing empty aggregated DA 
        demand curves.
        """

        self.Pwclear_DA = [0.0] * self.windowLength
        self.trial_cleared_quantity_DA = [0.0] * self.windowLength
        self.curve_DSO_DA = {}
        self.trial_clear_type_DA = [None] * self.windowLength
        for idx in range(self.windowLength):
            self.curve_DSO_DA[idx] = Curve(self.price_cap, self.num_samples)

    def curve_aggregator_DSO_RT(self, demand_curve_RT, Q_max):
        """ Function used to aggregate the substation-level RT demand curves
        into a DSO-level RT demand curve

        The substation curve is first passed through :meth:`curve_preprocess`
        (capped at ``DSO_Q_max`` and converted to wholesale prices) and then added
        to ``curve_DSO_RT``. If the incoming curve extends beyond ``Q_max``,
        ``DSO_Q_max`` is raised to match and the wholesale node supply curves are
        rebuilt so that trial clearing can still find an intersection.

        Args:
            demand_curve_RT (Curve): demand curve to be aggregated for real-time
                (retail price space, already scaled to the full DSO by the caller)
            Q_max (float): maximum capacity of the substation, in kW

        """
        if max(demand_curve_RT.quantities) > Q_max:
            print("Demand Curve range exceeds beyond Q_max, " +
                  "changing the LMP forecaster's Q_max to reflect that and extending the supply curve")
            self.DSO_Q_max = max(demand_curve_RT.quantities)
            self.update_wholesale_node_curve()
        substation_curve = deepcopy(self.curve_preprocess(demand_curve_RT, self.DSO_Q_max))
        self.curve_DSO_RT.curve_aggregator_DSO(substation_curve)
        self.curve_DSO_RT.update_price_caps()

    def curve_aggregator_DSO_DA(self, demand_curve_DA, Q_max):
        """ Function used to aggregate the substation-level DA demand curves into a DSO-level DA demand curve

        Same as :meth:`curve_aggregator_DSO_RT`, applied to each hour of the DA
        window. ``DSO_Q_max`` is raised (and the supply curves rebuilt) if any hour's
        demand curve exceeds both ``Q_max`` and the current ``DSO_Q_max``.

        Args:
            demand_curve_DA (dict): a collection of demand curves to be aggregated for day-ahead,
                indexed by hour of the DA window (retail price space, scaled to the full DSO)
            Q_max (float): maximum capacity of the substation, in kW

        """
        for idx in range(self.windowLength):
            if (max(demand_curve_DA[idx].quantities) > Q_max and
                max(demand_curve_DA[idx].quantities) > self.DSO_Q_max):
                print("Hour " + str(idx) + " Demand Curve range exceeds beyond Q_max," +
                      " changing the LMP forecaster's Q_max to reflect that and extending the supply curve")
                self.DSO_Q_max = max(demand_curve_DA[idx].quantities)
                self.update_wholesale_node_curve()
            substation_curve = deepcopy(self.curve_preprocess(demand_curve_DA[idx], self.DSO_Q_max))
            self.curve_DSO_DA[idx].curve_aggregator_DSO(substation_curve)
            self.curve_DSO_DA[idx].update_price_caps()

    def curve_preprocess(self, substation_demand_curve, Q_max):
        """ An internal shared function called by curve_aggregator_DSO_RT and
        curve_aggregator_DSO_DA functions to truncate the substation demand curve
        before aggregation as well as convert the retail prices into wholesale prices

        Args:
            substation_demand_curve (Curve): substation demand curve to be preprocessed
            Q_max (float): maximum capacity of the substation, in kW

        Returns:
            preprocessed_curve (Curve): preprocessed demand curve, in wholesale price space

        """
        preprocessed_curve = Curve(self.price_cap, self.num_samples)
        preprocessed_curve.prices = deepcopy(substation_demand_curve.prices)
        preprocessed_curve.quantities = deepcopy(substation_demand_curve.quantities)
        for i in range(self.num_samples):
            # Truncate the substation-level demand curve by maximum capacity of the substation
            preprocessed_curve.quantities[i] = min(Q_max, preprocessed_curve.quantities[i])
            # Convert the retail price into wholesale price
            preprocessed_curve.prices[i] = self.retail_rate_inverse(preprocessed_curve.prices[i])
        return preprocessed_curve

    def retail_rate(self, Pw):
        """ Function used to convert the wholesale prices into retail prices

        ``Pr = Pw * scale + distribution_charge_rate``

        Args:
            Pw (float): wholesale price, in $/kWh

        Returns:
            Pr (float): retail price, in $/kWh
        """
        Pr = deepcopy(Pw * self.scale + self.distribution_charge_rate)
        return Pr

    def retail_rate_inverse(self, Pr):
        """ Function used to convert the retail prices into wholesale prices

        ``Pw = (Pr - distribution_charge_rate) / scale`` (inverse of :meth:`retail_rate`)

        Args:
            Pr (float): retail price, in $/kWh

        Returns:
            Pw (float): wholesale price, in $/kWh
        """
        Pw = deepcopy((Pr - self.distribution_charge_rate) / self.scale)
        return Pw

    def set_Pwclear_RT(self, hour_of_day, day_of_week, lmp=False):
        """ Function used to implement the RT trial wholesale node clearing and update the Pwclear_RT value

        Two modes are supported:

        - ``lmp=False`` (no wholesale market result yet): clear ``curve_DSO_RT``
          against the wholesale node supply curve for the current day/hour with
          :meth:`trial_wholesale_clearing`. The resulting price is also stored as
          ``default_lmp`` so the substation loop can use it as a fallback LMP.
        - ``lmp=True`` (a wholesale RT result was received): take the quantity the
          wholesale market attributed to this DSO (``active_power_rt``, set by the
          substation loop) and evaluate the quadratic wholesale node curve at that
          quantity to obtain ``Pwclear_RT``. The clearing type is CONGESTED if that
          quantity exceeds ``DSO_Q_max``. If this fails for any reason the method
          falls back to the ``lmp=False`` behavior.

        Args:
            hour_of_day (int): current hour of the day
            day_of_week (int): current day of the week
            lmp (bool): True if a wholesale-market RT result is available
        """
        if lmp is False:
            self.Pwclear_RT, self.trial_cleared_quantity_RT, self.trial_clear_type_RT = \
                self.trial_wholesale_clearing(self.curve_ws_node[day_of_week][hour_of_day], 
                                              self.curve_DSO_RT, day_of_week, hour_of_day)
            self.default_lmp = self.Pwclear_RT
        else:
            try:
                # flex_cleared = 0.0
                # check to see if the bids were accepted or not, very small LMPs mean the market didn't converge
                # if (self.last_bid_c1 > self.lmp_rt[0]) and (self.lmp_rt[0] > 1e-3):
                #     flex_cleared = 0.5*(self.last_bid_c1-self.lmp_rt[0])/(self.last_bid_c2)
                #     self.trial_cleared_quantity_RT = self.last_unresponsive_load*1e3 + flex_cleared*1e3
                # else:
                #     self.trial_cleared_quantity_RT = self.active_power_rt

                self.trial_cleared_quantity_RT = self.active_power_rt

                self.Pwclear_RT = \
                    self.curve_a[day_of_week][hour_of_day] * self.trial_cleared_quantity_RT * \
                    self.trial_cleared_quantity_RT + self.curve_b[day_of_week][hour_of_day] * \
                    self.trial_cleared_quantity_RT + self.curve_c[day_of_week][hour_of_day]

                if self.trial_cleared_quantity_RT > self.DSO_Q_max:
                    self.trial_clear_type_RT = MarketClearingType.CONGESTED
                else:
                    self.trial_clear_type_RT = MarketClearingType.UNCONGESTED
            except Exception:
                self.Pwclear_RT, self.trial_cleared_quantity_RT, self.trial_clear_type_RT = \
                    self.trial_wholesale_clearing(self.curve_ws_node[day_of_week][hour_of_day],
                                                  self.curve_DSO_RT, day_of_week, hour_of_day)
                self.default_lmp = self.Pwclear_RT

    def set_Pwclear_DA(self, hour_of_day, day_of_week):
        """ Function used to implement the DA trial wholesale node clearing and update the Pwclear_DA value

        Each hour ``idx`` of the DA window is cleared against the wholesale node
        supply curve for the corresponding future day-of-week and hour-of-day
        (the window may wrap past midnight into the next day).

        Args:
            hour_of_day (int): current hour of the day (first hour of the DA window)
            day_of_week (int): current day of the week
        """
        for idx in range(self.windowLength):
            # map the window index onto the (day, hour) of the supply curve it falls in
            day = (day_of_week + (idx + hour_of_day) // 24) % 7
            hour = (hour_of_day + idx) % 24
            self.Pwclear_DA[idx], self.trial_cleared_quantity_DA[idx], \
                self.trial_clear_type_DA[idx] = self.trial_wholesale_clearing(self.curve_ws_node[day][hour],
                                                                              self.curve_DSO_DA[idx], day, hour)

    def get_prices_of_quantities(self, Q, day, hour):
        """ Returns the prices DSO quadratic curve cost for a list of quantities

        Evaluates the wholesale node supply curve ``a*Q^2 + b*Q + c`` directly
        (without sampling) for the given day and hour.

        Args:
            Q (list of float): quantities, in kW
            day (int): day of the week
            hour (int): hour of the day

        Returns:
            P (list of float): wholesale prices for the quantities, in $/kWh
        """
        P = [self.curve_a[day][hour] * quantity * quantity +
             self.curve_b[day][hour] * quantity + self.curve_c[day][hour]
             for quantity in Q]
        return P

    def trial_wholesale_clearing(self, curve_ws_node, curve_DSO, day, hour):
        """ Perform one wholesale trial clearing between the wholesale node supply
        curve and the aggregated DSO demand curve.

        Internal helper shared by :meth:`set_Pwclear_RT` and :meth:`set_Pwclear_DA`.
        Both curves are in wholesale price space. Two cases are handled:

        1. **Uncontrollable demand only** (``curve_DSO.uncontrollable_only``): the
           demand curve is a vertical line at ``curve_DSO.quantities[0]``, so the
           cleared quantity is that value and the price is linearly interpolated on
           the sampled supply curve (capped at ``price_cap``). Negative demand
           returns price 0 (business-as-usual case).
        2. **Price-responsive demand**: the supply curve is evaluated at the demand
           curve's quantity samples (or set to the TOU price when ``rate == 'TOU'``)
           and the samples are scanned for the first segment where the buyer price
           crosses from above to below the seller price. The intersection of the two
           line segments gives the cleared price and quantity. A vertical demand
           segment (two equal quantities) is intersected with a +/-0.1 kW secant of
           the supply curve instead; if that still fails the segment is widened
           backwards until a non-vertical segment is found. If no crossing exists
           the curve end points are used as a fallback.

        Args:
            curve_ws_node (Curve): Wholesale-node supply curve.
            curve_DSO (Curve): Aggregated DSO demand curve.
            day (int): Day-of-week index used for diagnostics and curve selection.
            hour (int): Hour-of-day index used for diagnostics and curve selection.

        Returns:
            tuple[float, float, MarketClearingType]:
                Cleared wholesale price ($/kWh), cleared quantity (kW), and clearing type.
                ``(inf, inf, FAILURE)`` is returned when the curves do not overlap.
                The type is CONGESTED when the cleared quantity exceeds ``DSO_Q_max``.
        """

        Pwclear = None
        cleared_quantity = None
        trial_clear_type = None
        cleared_price = None
        # Case 1: only uncontrollable demand -> vertical demand curve at quantities[0]
        if curve_DSO.uncontrollable_only:
            temp = curve_DSO.quantities[0]
            if temp < 0.0:
                log.info("Warning quantities submitted to DSO are negative. " +
                         "The returns are price set to 0, first quantity of the curve," +
                         "and MarketClearingType.UNCONGESTED. BAU case.")
                return 0.0, temp, MarketClearingType.UNCONGESTED
            if min(curve_ws_node.quantities) <= temp <= max(curve_ws_node.quantities):
                cleared_quantity = temp
                # linearly interpolate the supply price at the cleared quantity
                for idx in range(1, self.num_samples):
                    if curve_ws_node.quantities[idx - 1] < cleared_quantity < curve_ws_node.quantities[idx]:
                        cleared_price = curve_ws_node.prices[idx - 1] + (
                                cleared_quantity - curve_ws_node.quantities[idx - 1]) * (
                                curve_ws_node.prices[idx] - curve_ws_node.prices[idx - 1]) / (
                                curve_ws_node.quantities[idx] - curve_ws_node.quantities[idx - 1])
                    elif curve_ws_node.quantities[idx - 1] == cleared_quantity:
                        cleared_price = curve_ws_node.prices[idx - 1]
                    elif curve_ws_node.quantities[idx] == cleared_quantity:
                        cleared_price = curve_ws_node.prices[idx]
                clear_type = MarketClearingType.UNCONGESTED
                cleared_price = min(cleared_price, self.price_cap)
                return cleared_price, cleared_quantity, clear_type
            else:
                log.info("dso quantities: curve_ws_node" + str(curve_ws_node.quantities))
                log.info("ERROR dso min: " + str(min(curve_ws_node.quantities)) + ", max: " +
                         str(max(curve_ws_node.quantities)) + " curve_DSO.quantities[0] " +
                         str(curve_DSO.quantities[0]))
                log.info("dso quantities: curve_DSO" + str(curve_DSO.quantities))
                return float('inf'), float('inf'), MarketClearingType.FAILURE
        else:
            # Case 2: price-responsive demand -> find where the demand and supply curves cross
            # check that the two curves overlap on the quantity axis
            max_q = min(max(curve_ws_node.quantities), max(curve_DSO.quantities))
            min_q = max(min(curve_ws_node.quantities), min(curve_DSO.quantities))
            if max_q <= min_q:
                log.info("ERROR dso min: " + str(min_q) + ", max: " + str(max_q))
                return float('inf'), float('inf'), MarketClearingType.FAILURE

            # x, buyer_prices, seller_prices = \
            #     resample_curve_for_market(curve_DSO.quantities, curve_DSO.prices,
            #                               curve_ws_node.quantities, curve_ws_node.prices)
            # Sample the supply curve at the same quantities as the demand curve so the two
            # can be compared point by point
            buyer_prices = curve_DSO.prices
            buyer_quantities = curve_DSO.quantities
            seller_quantities = buyer_quantities
            if self.rate == 'TOU':
                # flat time-of-use price from the schedule server (DSO buses are 1-indexed)
                seller_prices = []
                tou_price = self.gproxy.read_tou_schedules("tou_price", self.current_time, self.dso_bus-1)
                for _ in curve_DSO.prices:
                    seller_prices.append(tou_price)
            else:
                seller_prices = self.get_prices_of_quantities(buyer_quantities, day, hour)

            # seller_prices[0]=0.0
            # force the supply curve to the price cap at the end so a crossing always exists
            seller_prices[-1] = self.price_cap
            # buyer_quantities, buyer_prices = resample_curve(curve_DSO.quantities, curve_DSO.prices,
            #                                                 min_q, max_q, self.num_samples)
            # seller_quantities, seller_prices = resample_curve(curve_ws_node.quantities, curve_ws_node.prices,
            #                                                   min_q, max_q, self.num_samples)
            for idx in range(len(buyer_quantities) - 1):
                # demand price is above supply at idx and below it at idx+1 -> curves cross in this segment
                if buyer_prices[idx] > seller_prices[idx] and buyer_prices[idx + 1] < seller_prices[idx + 1]:
                    idx_old = idx
                    index_delta = 1
                    if idx < self.num_samples and buyer_quantities[idx] == buyer_quantities[idx + index_delta]:
                        # vertical demand segment: intersect it with a short secant of the supply curve
                        p1 = (buyer_quantities[idx], buyer_prices[idx])
                        p2 = (buyer_quantities[idx + index_delta], buyer_prices[idx + index_delta])
                        quantity_point = [buyer_quantities[idx] - 0.1, buyer_quantities[idx] + 0.1]
                        price_point = self.get_prices_of_quantities(quantity_point, day, hour)
                        p3 = (quantity_point[0], price_point[0])
                        p4 = (quantity_point[1], price_point[1])
                        Pwclear, cleared_quantity = get_intersect(p1, p2, p3, p4)
                    else:
                        # ordinary segment: intersect demand and supply line segments
                        p1 = (buyer_quantities[idx], buyer_prices[idx])
                        p2 = (buyer_quantities[idx + index_delta], buyer_prices[idx + index_delta])
                        p3 = (seller_quantities[idx], seller_prices[idx])
                        p4 = (seller_quantities[idx + index_delta], seller_prices[idx + index_delta])
                        Pwclear, cleared_quantity = get_intersect(p1, p2, p3, p4)
                    if Pwclear == float('inf'):
                        # segments were parallel; widen the segment backwards past repeated
                        # quantities until it has a non-zero width and retry
                        # if buyer_quantities[idx] == buyer_quantities[idx + index_delta]:
                        log.info(" Warning dso clearing problem points -- buyer_quantities[idx]: " + str(
                            buyer_quantities[idx]) +
                                 " buyer_quantities[idx + index_delta]: " + str(buyer_quantities[idx + index_delta]))
                        log.info(" Warning dso clearing problem points -- buyer_quantities: " + str(buyer_quantities) +
                                 " buyer_prices : " + str(buyer_prices) + " seller_prices: " + str(seller_prices) +
                                 " day: " + str(day) + " hour: " + str(hour))
                        for i in range(idx_old):
                            if buyer_quantities[idx] == buyer_quantities[idx + index_delta]:
                                idx = idx - 1
                                index_delta = index_delta + 1
                            else:
                                break  # break here
                            if i == idx_old - 1:
                                log.info(
                                    " Error dso clearing problem points -- buyer_quantities: " + str(buyer_quantities) +
                                    " buyer_prices : " + str(buyer_prices) + " seller_prices: " + str(seller_prices) +
                                    " day: " + str(day) + " hour: " + str(hour))
                        p1 = (buyer_quantities[idx], buyer_prices[idx])
                        p2 = (buyer_quantities[idx + index_delta], buyer_prices[idx + index_delta])
                        p3 = (seller_quantities[idx], seller_prices[idx])
                        p4 = (seller_quantities[idx + index_delta], seller_prices[idx + index_delta])
                        Pwclear, cleared_quantity = get_intersect(p1, p2, p3, p4)
                    if Pwclear == float('inf'):
                        log.info(" Error dso no intersection: " + str(buyer_quantities) +
                                 " buyer_prices : " + str(buyer_prices) + " seller_prices: " + str(seller_prices) +
                                 " day: " + str(day) + " hour: " + str(hour))
                    if cleared_quantity > self.DSO_Q_max:
                        trial_clear_type = MarketClearingType.CONGESTED
                    else:
                        trial_clear_type = MarketClearingType.UNCONGESTED
                    return Pwclear, cleared_quantity, trial_clear_type

            log.info("Failure dso intersection not found (not supposed to happen)." +
                     " buyer_quantities: " + str(buyer_quantities) +
                     ", buyer_prices: " + str(buyer_prices) +
                     ", seller_prices: " + str(seller_prices))

            # Fallback when no crossing was found: if demand is above supply everywhere,
            # clear at the high-quantity end; otherwise clear at the low-quantity end
            if buyer_prices[0] > seller_prices[0]:
                if max_q == max(curve_ws_node.quantities):
                    Pwclear = buyer_prices[-1]
                    cleared_quantity = buyer_quantities[-1]
                    trial_clear_type = MarketClearingType.CONGESTED
                elif max_q == max(curve_DSO.quantities):
                    Pwclear = seller_prices[-1]
                    cleared_quantity = seller_quantities[-1]
                    trial_clear_type = MarketClearingType.UNCONGESTED
            else:
                if min_q == min(curve_ws_node.quantities):
                    Pwclear = buyer_prices[0]
                    cleared_quantity = buyer_quantities[0]
                    trial_clear_type = MarketClearingType.UNCONGESTED
                elif min_q == min(curve_DSO.quantities):
                    Pwclear = seller_prices[0]
                    cleared_quantity = seller_quantities[0]
                    trial_clear_type = MarketClearingType.UNCONGESTED
            return Pwclear, cleared_quantity, trial_clear_type

    def substation_supply_curve_RT(self, retail_obj):
        """ Build the RT substation supply curve sent from the DSO to the retail market.

        The RT trial-cleared wholesale price ``Pwclear_RT`` is converted to a retail
        price ``Prclear_RT`` and turned into a supply curve in one of three ways:

        - **Transformer degradation enabled**: :meth:`supply_curve` builds a curve that
          is ``Prclear_RT`` plus a transformer owning-cost adder that grows with loading.
        - **Congested** (``trial_cleared_quantity_RT`` > retail ``Q_max``): the curve is
          flat at ``Prclear_RT`` up to the retail ``Q_max`` and then ramps linearly by
          ``FeederCongPrice`` per kW up to ``DSO_Q_max`` (capped at ``price_cap``).
        - **Uncongested**: the curve is flat at ``Prclear_RT`` from 0 to ``DSO_Q_max``.

        Args:
            retail_obj (RetailMarket): Retail market object providing feeder constraints
                (``Q_max``, ``FeederCongCapacity``, ``FeederPkDemandCapacity``,
                ``FeederCongPrice``, ``maxPuLoading``, ``TOC_dict``) and RT buyer curve context.

        Returns:
            Curve: RT substation supply curve in retail-price space.
        """

        FeederCongCapacity = retail_obj.FeederCongCapacity
        FeederPkDemandCapacity = retail_obj.FeederPkDemandCapacity
        Q_max_retail = retail_obj.Q_max
        Q_max_DSO = self.DSO_Q_max
        maxPuLoading = retail_obj.maxPuLoading
        TOC_dict = retail_obj.TOC_dict
        Prclear_RT = self.retail_rate(self.Pwclear_RT)
        # price cap of the supply_curve has to be the retail price cap
        supply_curve_RT = Curve(self.retail_rate(self.price_cap), self.num_samples)
        max_buyer = retail_obj.curve_buyer_RT.quantities[0]
        max_retail = max(max_buyer, Q_max_retail)
        if self.transformer_degradation:
            supply_curve_RT.quantities, supply_curve_RT.prices = \
                self.supply_curve(Prclear_RT, FeederCongCapacity, FeederPkDemandCapacity,
                                  self.num_samples, Q_max_retail, maxPuLoading, TOC_dict)
        elif self.trial_cleared_quantity_RT > Q_max_retail:
            # the DSO's Q_max has been increased
            # after observing buyer bids to be higher than the substation Q max
            # flat price up to the retail Q_max ...
            id_original_Q_max = int(Q_max_retail / (Q_max_DSO / self.num_samples))
            price_range_original_Q_max = np.array([Prclear_RT] * id_original_Q_max)
            # ... then a linear congestion ramp from the retail Q_max to the DSO Q_max
            range_congestion = self.num_samples - id_original_Q_max
            congestion_quantity = Q_max_DSO - Q_max_retail
            # placeholder for congestion surcharge
            price_max_congestion = congestion_quantity * retail_obj.FeederCongPrice
            price_range_congestion = np.linspace(Prclear_RT, Prclear_RT + price_max_congestion, range_congestion)
            price_range_congestion[price_range_congestion > self.price_cap] = self.price_cap
            supply_curve_RT.prices = np.concatenate((price_range_original_Q_max, price_range_congestion))
            supply_curve_RT.quantities = np.linspace(0, Q_max_DSO, self.num_samples)
        # if self.trial_cleared_quantity_RT > Q_max_DSO:
        #     id_original_Q_max = int(max_retail / (self.trial_cleared_quantity_RT / self.num_samples))
        #     price_range_original_Q_max = np.array([Prclear_RT] * id_original_Q_max)
        #     range_congestion = self.num_samples - id_original_Q_max
        #     congestion_quantity = self.trial_cleared_quantity_RT - max_retail
        #     # placeholder for congestion surcharge
        #     price_max_congestion = congestion_quantity * retail_obj.FeederCongPrice
        #     price_range_congestion = np.linspace(Prclear_RT, Prclear_RT + price_max_congestion, range_congestion)
        #     price_range_congestion[price_range_congestion > self.price_cap] = self.price_cap
        #     supply_curve_RT.prices = np.concatenate((price_range_original_Q_max, price_range_congestion))
        #     supply_curve_RT.quantities = np.linspace(0, self.trial_cleared_quantity_RT, self.num_samples)
        # elif self.trial_cleared_quantity_RT <= Q_max_DSO:
        #     id_original_Q_max = int(max_retail / (Q_max_DSO / self.num_samples))
        #     price_range_original_Q_max = np.array([Prclear_RT] * id_original_Q_max)
        #     range_congestion = self.num_samples - id_original_Q_max
        #     congestion_quantity = Q_max_DSO - max_retail
        #     # placeholder for congestion surcharge
        #     price_max_congestion = congestion_quantity * retail_obj.FeederCongPrice
        #     price_range_congestion = np.linspace(Prclear_RT, Prclear_RT + price_max_congestion, range_congestion)
        #     price_range_congestion[price_range_congestion > self.price_cap] = self.price_cap
        #     supply_curve_RT.prices = np.concatenate((price_range_original_Q_max, price_range_congestion))
        #     supply_curve_RT.quantities = np.linspace(0, Q_max_DSO, self.num_samples)
        else:
            # uncongested: flat supply at the retail equivalent of the trial-cleared price
            # supply_curve_RT.quantities = np.linspace(0, max_retail, self.num_samples)
            supply_curve_RT.quantities = np.linspace(0, Q_max_DSO, self.num_samples)
            supply_curve_RT.prices = np.array([Prclear_RT] * self.num_samples)
        return supply_curve_RT

    def substation_supply_curve_DA(self, retail_obj):
        """ Build the DA substation supply curves sent from the DSO to the retail market.

        Same construction as :meth:`substation_supply_curve_RT`, applied to each
        hour of the DA window using ``Pwclear_DA[idx]``, with one difference: in the
        congested case the curve spans 0 to ``trial_cleared_quantity_DA[idx]``
        (rather than ``DSO_Q_max``), and in the uncongested case it spans 0 to the
        retail ``Q_max``.

        Args:
            retail_obj (RetailMarket): Retail market object providing feeder constraints
                and DA buyer curve context.

        Returns:
            dict[int, Curve]: Hour-indexed DA substation supply curves in retail-price space.
        """

        FeederCongCapacity = retail_obj.FeederCongCapacity
        FeederPkDemandCapacity = retail_obj.FeederPkDemandCapacity
        Q_max_retail = retail_obj.Q_max
        Q_max_DSO = self.DSO_Q_max
        maxPuLoading = retail_obj.maxPuLoading
        TOC_dict = retail_obj.TOC_dict
        Prclear_DA = [0.0] * self.windowLength
        supply_curve_DA = {}
        for idx in range(self.windowLength):
            Prclear_DA[idx] = self.retail_rate(self.Pwclear_DA[idx])
            # price cap of the supply_curve has to be the retail price cap
            supply_curve_DA[idx] = Curve(self.retail_rate(self.price_cap), self.num_samples)

        if self.transformer_degradation:
            for idx in range(self.windowLength):
                supply_curve_DA[idx].quantities, supply_curve_DA[idx].prices = self.supply_curve(Prclear_DA[idx],
                                                                                                 FeederCongCapacity,
                                                                                                 FeederPkDemandCapacity,
                                                                                                 self.num_samples,
                                                                                                 Q_max_retail,
                                                                                                 maxPuLoading, TOC_dict)
        else:
            for idx in range(self.windowLength):
                if self.trial_cleared_quantity_DA[idx] > Q_max_retail:
                    # the DSO's Q_max has been increased
                    # after observing buyer bids to be higher than the substation Q max
                    # flat price up to the retail Q_max, then a linear congestion ramp
                    id_original_Q_max = int(Q_max_retail / (self.trial_cleared_quantity_DA[idx] / self.num_samples))
                    price_range_original_Q_max = np.array([Prclear_DA[idx]] * id_original_Q_max)
                    range_congestion = self.num_samples - id_original_Q_max
                    congestion_quantity = self.trial_cleared_quantity_DA[idx] - Q_max_retail
                    # placeholder for congestion surcharge
                    price_max_congestion = congestion_quantity * retail_obj.FeederCongPrice
                    price_range_congestion = np.linspace(Prclear_DA[idx], Prclear_DA[idx] + price_max_congestion,
                                                         range_congestion)
                    price_range_congestion[price_range_congestion > self.price_cap] = self.price_cap
                    supply_curve_DA[idx].prices = np.concatenate((price_range_original_Q_max, price_range_congestion))
                    supply_curve_DA[idx].quantities = np.linspace(0, self.trial_cleared_quantity_DA[idx],
                                                                  self.num_samples)
                else:
                    # uncongested: flat supply at the retail equivalent of the trial-cleared price
                    supply_curve_DA[idx].quantities = np.linspace(0, Q_max_retail, self.num_samples)
                    supply_curve_DA[idx].prices = np.array([Prclear_DA[idx]] * self.num_samples)
        return supply_curve_DA

    def supply_curve(self, Prclear, FeederCongCapacity, FeederPkDemandCapacity, num_samples, Q_max, maxPuLoading,
                     TOC_dict):
        """ Build a retail supply curve with a transformer owning-cost adder.

        Internal helper shared by :meth:`substation_supply_curve_RT` and
        :meth:`substation_supply_curve_DA` when transformer degradation is enabled.
        It first forms a piecewise baseline price curve using the feeder peak-demand
        and congestion thresholds, then adds a per-kW owning-cost component derived
        from :meth:`generate_TOC`, so that the price rises as transformer loading
        (and therefore aging) increases.

        Note that the peak-demand and congestion prices are currently both set to
        ``Prclear``, so the baseline is flat and the only slope comes from the
        owning-cost adder.

        Args:
            Prclear (float): Base retail clearing price in $/kWh.
            FeederCongCapacity (float): Feeder congestion threshold (quantity axis).
            FeederPkDemandCapacity (float): Feeder peak-demand threshold (quantity axis).
            num_samples (int): Number of curve sample points.
            Q_max (float): Substation quantity limit used for curve scaling.
            maxPuLoading (float): Maximum per-unit loading considered for TOC.
            TOC_dict (dict): Transformer owning-cost configuration parameters.

        Returns:
            tuple[np.ndarray, list[float]]:
                - SupplyQuantities: sampled quantities from 0 to ``Q_max * maxPuLoading``.
                - SupplyPrices: sampled prices in $/kWh after adding degradation adder.

        Notes:
            - ``self.dollarsPerKW`` is updated as a side effect.
            - ``generate_TOC(60, ...)`` is used, so the adder is computed on a 60-minute basis.
        """
        FeederCongPrice = Prclear
        FeederPkDemandPrice = Prclear
        SupplyQuantities = np.linspace(0, Q_max * maxPuLoading, num_samples)
        SupplyPrices = [0.0 for _ in range(num_samples)]
        for i in range(len(SupplyQuantities)):
            if FeederPkDemandCapacity <= FeederCongCapacity:
                if SupplyQuantities[i] < FeederPkDemandCapacity:
                    SupplyPrices[i] = Prclear
                elif (SupplyQuantities[i] > FeederPkDemandCapacity) and (SupplyQuantities[i] < FeederCongCapacity):
                    SupplyPrices[i] = FeederPkDemandPrice
                else:
                    SupplyPrices[i] = FeederCongPrice
            if FeederPkDemandCapacity > FeederCongCapacity:
                if SupplyQuantities[i] < FeederCongCapacity:
                    SupplyPrices[i] = Prclear
                else:
                    SupplyPrices[i] = FeederCongPrice

        # cost per 60 minutes (so kW is same as kWh)
        dollars, pu_loading = self.generate_TOC(60, maxPuLoading, num_samples, TOC_dict)

        self.dollarsPerKW = [0 for _ in range(len(SupplyQuantities))]
        for i in range(len(pu_loading)):
            if pu_loading[i] != 0:
                self.dollarsPerKW[i] = dollars[i] / (pu_loading[i] * Q_max)

        for i in range(len(SupplyQuantities)):
            SupplyPrices[i] = SupplyPrices[i] + self.dollarsPerKW[i]

        return SupplyQuantities, SupplyPrices

    def generate_TOC(self, costInterval, maxPuLoad, num_samples, TOC_dict):
        """ Compute transformer total owning cost (TOC) of transformer over
        sampled loading points.

        For each of ``num_samples`` constant per-unit loading levels up to
        ``maxPuLoad``, the transformer hot-spot temperature is simulated over
        ``OperatingPeriod`` minutes (IEEE C57.91-style top-oil and winding rise
        model). This gives an aging acceleration factor ``F_AA``, its time average
        ``F_EQA``, and the projected life ``L = Base_Year / F_EQA``. The total owning
        cost ``TOC = BP + A*P_NLL + B*P_LL`` is then amortized over ``L`` and expressed
        as dollars per ``costInterval`` minutes.

        Args:
            costInterval (int): Cost accumulation interval in minutes.
            maxPuLoad (float): Maximum per-unit loading factor.
            num_samples (int): Number of sampled loading points.
            TOC_dict (dict): Transformer thermal/economic parameters
                (see :class:`~tesp_support.dsot.retail_market.RetailMarket`).

        Returns:
            tuple[list[float], list[float]]:
                - DollarsForPlot: Cost values over sampled loading points.
                - LoadsForPlot: Per-unit loading points used for plotting.

        Notes:
            ``self.Feqa_T`` is updated as a side effect with the equivalent aging
            factor per hour for each loading level (recorded in the DSO metrics).
        """
        # Import TOC dictionary
        OperatingPeriod = TOC_dict['OperatingPeriod']
        timeStep = TOC_dict['timeStep']
        Tamb = TOC_dict['Tamb']
        delta_T_TO_init = TOC_dict['delta_T_TO_init']
        delta_T_W_init = TOC_dict['delta_T_W_init']
        BP = TOC_dict['BP']
        toc_A = TOC_dict['toc_A']
        toc_B = TOC_dict['toc_B']
        Base_Year = TOC_dict['Base_Year']
        P_Rated = TOC_dict['P_Rated']
        NLL_rate = TOC_dict['NLL_rate']
        LL_rate = TOC_dict['LL_rate']
        Sec_V = TOC_dict['Sec_V']
        TOU_TOR = TOC_dict['TOU_TOR']
        TOU_GR = TOC_dict['TOU_GR']
        Oil_n = TOC_dict['Oil_n']
        Wind_m = TOC_dict['Wind_m']
        delta_T_TOR = TOC_dict['delta_T_TOR']
        delta_T_ave_wind_R = TOC_dict['delta_T_ave_wind_R']

        plotLoadDelta = maxPuLoad / num_samples
        T_amb = [Tamb for _ in range(OperatingPeriod)]
        F_AA = [0 for _ in range(OperatingPeriod)]
        P_NLL = P_Rated * NLL_rate / 100
        P_LL = P_Rated * LL_rate / 100
        R_ratio = P_LL / P_NLL
        delta_T_hotspot_R = delta_T_ave_wind_R + 15
        delta_T_WR = delta_T_hotspot_R - delta_T_TOR

        # Variable Initialization
        delta_T_TO = [0 for _ in range(OperatingPeriod)]
        delta_T_W = [0 for _ in range(OperatingPeriod)]
        T_HS = [0 for _ in range(OperatingPeriod)]

        # Computing TOC
        TOC = BP + toc_A * P_NLL + toc_B * P_LL
        I_rated = P_Rated / Sec_V

        LoadsForPlot = None
        plotLoadlevel = 0  # pu load level initialized to zero
        DollarsForPlot = [0 for _ in range(num_samples)]
        self.Feqa_T = [0 for _ in range(num_samples)]
        for Iterator in range(num_samples):
            plotLoadlevel = plotLoadlevel + plotLoadDelta
            I_load = [I_rated * plotLoadlevel for _ in range(OperatingPeriod)]
            for t in range(OperatingPeriod):
                # Computing hot-spot temperature
                K_U = I_load[t] / I_rated
                delta_T_TO_SS = delta_T_TOR * ((((K_U ** 2) * R_ratio + 1) / (R_ratio + 1)) ** Oil_n)
                delta_T_W_SS = delta_T_WR * (K_U ** (2 * Wind_m))
                delta_T_TO[t] = (delta_T_TO_SS - delta_T_TO_init) * (1 - math.exp(-t / TOU_TOR)) + delta_T_TO_init
                delta_T_W[t] = (delta_T_W_SS - delta_T_W_init) * (1 - math.exp(-t / TOU_GR)) + delta_T_W_init
                T_HS[t] = T_amb[t] + delta_T_TO[t] + delta_T_W[t]

                # Computing aging acceleration factor F_AA
                F_AA[t] = math.exp((15000 / (110 + 273)) - (15000 / (T_HS[t] + 273)))

            # Computing equivalent aging acceleration factor F_AA over operating interval
            F_EQA_num = 0
            F_EQA_den = 0
            for t in range(OperatingPeriod):
                F_EQA_num = F_EQA_num + F_AA[t] * timeStep
                F_EQA_den = F_EQA_den + timeStep
            F_EQA = F_EQA_num / F_EQA_den  # unit per day

            # to include loss of life as FEQA per hour in metrics colector
            self.Feqa_T[Iterator] = F_EQA / 24  # unit per hour

            # Computing Projected lifetime L in years
            L = Base_Year / F_EQA

            # Computing $ per operating period
            dollars_per_period = (TOC / (L * 365 * 24 * 60)) * costInterval
            DollarsForPlot[Iterator] = dollars_per_period
            LoadsForPlot = [plotLoadDelta * i for i in range(num_samples)]

        return DollarsForPlot, LoadsForPlot

    # ------------------------------------------------------------------------
    # HELICS subscription callbacks. The substation loop maps each of these to
    # a topic (e.g. 'lmp_rt_<bus>', 'cleared_q_da_<bus>') in its topic map and
    # calls them with the raw string value whenever the subscription updates.
    # ------------------------------------------------------------------------

    def set_ref_load(self, ref_load):
        """ Set reference (base case) substation load, used when the DSO has no
        GridLAB-D feeders and runs from a reference load profile instead.

        Args:
            ref_load (str): Total substation load as a (possibly complex) power
                string; parsed to kW and stored in ``total_load``.
        """
        val = parse_kw(ref_load)
        self.total_load = val

    def set_total_load(self, total_load):
        """ Set the measured substation load reported by GridLAB-D.

        Args:
            total_load (str): Total substation load as a (possibly complex) power
                string; parsed to kW and stored in ``total_load``.
        """
        val = parse_kw(total_load)
        self.total_load = val

    def set_ind_load(self, industrial_load):
        """ Set the current industrial load of the substation (from the
        industrial load player).

        Args:
            industrial_load (str): industrial load as a (possibly complex) power
                string; parsed to kW and stored in ``ind_load``.
        """
        val = parse_kw(industrial_load)
        self.ind_load = val

    def set_ind_load_da(self, industrial_load_da):
        """ Set the day-ahead industrial load forecast for the DA horizon.

        Args:
            industrial_load_da (str): JSON-encoded array of industrial load values
                in MW; converted to kW and stored in ``ind_load_da``.
        """
        temp = json.loads(industrial_load_da)
        self.ind_load_da = np.array(temp) * 1000.0

    def set_ref_load_da(self, ref_load_da):
        """ Set the day-ahead reference (base case) load forecast.

        Args:
            ref_load_da (str): JSON-encoded array of reference load values for the
                DA horizon, in MW (converted to kW by the substation loop).
        """
        self.ref_load_da = json.loads(ref_load_da)

    def set_lmp_da(self, val):
        """ Set the day-ahead LMPs received from the wholesale market.

        Args:
            val (str): JSON-encoded array of hourly DA LMPs for this bus, in $/MWh.
        """
        self.lmp_da = json.loads(val)

    def set_lmp_rt(self, val):
        """ Set the real-time LMP received from the wholesale market.

        Args:
            val (str): JSON-encoded RT LMP for this bus, in $/MWh (read as
                ``lmp_rt[0]`` by the substation loop).
        """
        self.lmp_rt = json.loads(val)

    def set_cleared_q_da(self, val):
        """Set day-ahead quantities cleared for this DSO by the wholesale market.

        Args:
            val (str): JSON-encoded array of hourly DA cleared quantities, in MW.
        """
        self.cleared_q_da = json.loads(val)

    def set_cleared_q_rt(self, val):
        """Set real-time quantity cleared for this DSO by the wholesale market.

        Args:
            val (str): JSON-encoded RT cleared quantity, in MW.
        """
        self.cleared_q_rt = json.loads(val)

    def test_function(self):
        """ Test function with the only purpose of returning the name of the object

        Returns:
            str: The name of the market object (debug helper).
        """

        return self.name


def test():
    """Run an ad hoc smoke test for DSOMarket RT/DA clearing workflows.

    This helper constructs sample DSO/retail objects, submits representative bids,
    executes clearing, and prints/plots outputs for manual inspection.
    """
    
    import matplotlib.pyplot as plt

    from .retail_market import RetailMarket

    def test_dso_clearing_RT():
        """Run a representative real-time (RT) DSO + retail clearing scenario.

        Builds a DSO and retail market, submits sample RT buyer bids, scales them
        to the DSO, performs the RT trial wholesale clearing, builds the substation
        supply curve, clears the retail market, and plots/prints the results.

        Returns:
            None.
        """
        # Dictionary for DSO, Retail agent and TOC calculation
        dso_dict = {
            'windowLength': 48,
            'pricecap': 0.3,
            'num_samples': 1000,
            'DSO_Q_max': 14875000,
            'transformer_degradation': False,
            'distribution_charge_rate': 0.04,
            'dso_retail_scaling': 1.25,
            "number_of_customers": 3680144,
            "number_of_gld_homes": 306,
            "RCI_customer_count_mix": {
                "residential": 0.8357,
                "commercial": 0.1265,
                "industrial": 0.0379
            },
        }

        retail_dict = {
            "num_samples": 1000,
            "pricecap": 1 * 1.25,
            # price cap of the retail agent has to be price cap of the DSO agent multiplies retail rate
            "Q_max": 14875000,
            "maxPuLoading": 1.5,
            "windowLength": 48,
            'OperatingPeriod': 24 * 60,
            'timeStep': 1,
            'Tamb': 30,
            'delta_T_TO_init': 25,
            'delta_T_W_init': 25,
            'BP': 100000,
            'toc_A': 1,
            'toc_B': 1,
            'Base_Year': 180000 / 8760,
            'P_Rated': 2.5e6,
            'NLL_rate': 0.3,
            'LL_rate': 1.0,
            'Sec_V': 69000,
            'TOU_TOR': 1.25 * 60,
            'TOU_GR': 5,
            'Oil_n': 0.8,
            'Wind_m': 0.8,
            'delta_T_TOR': 55,
            'delta_T_ave_wind_R': 65,
            'distribution_charge_rate': 0.04
        }

        # Instantiate DSO agent
        DSO = DSOMarket(dso_dict, 'www')

        # Instantiate Retail agent
        market = RetailMarket(retail_dict, "retail_1")

        # Retail agent initializes the RT retail market
        market.clean_bids_RT()

        # Retail agent collects RT bids from DERs
        buyer_bid_1 = [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                       [50.0, 0.06622106443620661]]
        market.curve_aggregator_RT('Buyer', buyer_bid_1, 'abc')

        buyer_bid_2 = [[-5.0, 0.18590669596595727], [0, 0.14961564637563854], [0, 0.11412489053123773],
                       [50.0, 0.077833840940919]]
        market.curve_aggregator_RT('Buyer', buyer_bid_2, 'def')

        buyer_bid_3 = [[-5.0, 0.17548732414146312], [0, 0.13500968174215666], [0, 0.1287308551647196],
                       [50.0, 0.08825321276541313]]
        market.curve_aggregator_RT('Buyer', buyer_bid_3, 'ghi')

        buyer_bid_4 = [[-5.0, 0.18667559364692246], [0, 0.1507218182969266], [0, 0.11301871860994966],
                       [50.0, 0.0770649432599538]]
        market.curve_aggregator_RT('Buyer', buyer_bid_4, 'jkl')

        buyer_bid_5 = [[-5.0, 0.17887117592152127], [0, 0.1373476742467282], [0, 0.12639286266014807],
                       [50.0, 0.08486936098535501]]
        market.curve_aggregator_RT('Buyer', buyer_bid_5, 'mno')

        buyer_bid_6 = [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]]
        market.curve_aggregator_RT('Buyer', buyer_bid_6, 'xsf')

        buyer_bid_7 = [[900, 0.25], [900, 0.1]]
        market.curve_aggregator_RT('Buyer', buyer_bid_7, 'sdf')

        # unscaled_quantities = market.curve_buyer_RT
        # market.curve_buyer_RT.quantities
        market.curve_buyer_RT.quantities = market.curve_buyer_RT.quantities * (
                (DSO.num_of_customers + 2150000.0) * DSO.customer_count_mix_residential / DSO.number_of_gld_homes)
        # market.curve_buyer_RT.prices = market.curve_buyer_RT.prices/1e3
        # DSO agent initializes the RT trial wholesale clearing
        DSO.clean_bids_RT()
        DSO.update_wholesale_node_curve()

        # Current time
        hour_of_day = 8
        day_of_week = 4

        # Retail agent send aggregated RT substation demand curve to DSO agent
        DSO.curve_aggregator_DSO_RT(market.curve_buyer_RT, DSO.DSO_Q_max)
        plt.title('DSO Clearing')
        plt.plot(market.curve_buyer_RT.quantities, market.curve_buyer_RT.prices,
                 label='Aggregated demand curve before preprocessing')
        plt.plot(DSO.curve_DSO_RT.quantities, DSO.curve_DSO_RT.prices, label='Aggregated demand curve at DSO level')
        plt.plot(DSO.curve_ws_node[day_of_week][hour_of_day].quantities,
                 DSO.curve_ws_node[day_of_week][hour_of_day].prices, label='wholesale node supply curve')
        plt.axvline(dso_dict['DSO_Q_max'], label='Original Q max', linewidth=2.0, color='r')
        plt.axvline(max(DSO.curve_ws_node[day_of_week][hour_of_day].quantities), label='Adjusted Q max', linewidth=2.0,
                    color='g')

        plt.xlabel('Quantity (kW)')
        plt.ylabel('Price ($/kWh)')
        plt.legend(loc='best')
        plt.show()

        # DSO agent conducts RT trial wholesale node clearing to determine the RT wholesale cleared price
        DSO.set_Pwclear_RT(hour_of_day, day_of_week)

        # Wholesale RT cleared results
        print("Wholesale trial cleared price: ", str(DSO.Pwclear_RT))
        print("Wholesale trial cleared quantity: ", str(DSO.trial_cleared_quantity_RT))
        # print("Wholesale trial clear type: ", str(DSO.trial_clear_type_RT))

        # DSO agent generate the RT substation supply curve and passed it to retail marekt agent
        market.curve_seller_RT = DSO.substation_supply_curve_RT(market)

        plt.plot(market.curve_seller_RT.quantities, market.curve_seller_RT.prices, label='Substation supply curve',
                 linewidth=2.0)
        plt.title('Retail Clearing')
        plt.plot(market.curve_buyer_RT.quantities, market.curve_buyer_RT.prices, label='Aggregated curve',
                 linewidth=2.0)
        plt.axvline(retail_dict['Q_max'], label='Original Q max', linewidth=2.0, color='r')
        plt.axvline(max(DSO.curve_ws_node[day_of_week][hour_of_day].quantities), label='Adjusted Q max', linewidth=2.0,
                    color='g')

        plt.xlabel('Quantity kW')
        plt.ylabel('Price ($/kWh)')
        plt.legend(loc='best')
        plt.show()

        # Retail agent clear the RT market
        market.clear_market_RT(DSO.transformer_degradation, market.Q_max)

        # Retail RT cleared results
        print("Retail cleared price:", market.cleared_price_RT)
        print("Retail cleared quantity:", market.cleared_quantity_RT)
        print("Retail clear type:", market.clear_type_RT)
        print("Retail congestion surcharge:", market.congestion_surcharge_RT)

    # dollars, pu_loading = DSO.generate_TOC(60, retail_dict['maxPuLoading'], retail_dict['num_samples'],
    #                                        retail_dict)  # cost per 60 minutes (so kW is same as kWh)
    #
    # plt.plot(pu_loading, np.array(dollars)/1000.0,
    #          label='Aggregated demand curve before preprocessing')
    # plt.xlabel('Quantity (p.u)')
    # plt.ylabel('Cost ($)')
    # plt.legend(loc='best')
    # plt.title('TOC')
    # plt.show()

    def test_dso_clearing_DA():
        """Run a representative day-ahead (DA) DSO + retail clearing scenario.

        Same as ``test_dso_clearing_RT`` but for the DA window, with one bid
        curve per hour.

        Returns:
            None.
        """
        # Dictionary for DSO, Retail agent and TOC calculation

        dso_dict = {
            'windowLength': 48,
            'pricecap': 0.3,
            'num_samples': 1000,
            'DSO_Q_max': 14875000,
            'transformer_degradation': False,
            'distribution_charge_rate': 0.04,
            'dso_retail_scaling': 1.25,
            "number_of_customers": 3680144,
            "number_of_gld_homes": 306,
            "RCI_customer_count_mix": {
                "residential": 0.8357,
                "commercial": 0.1265,
                "industrial": 0.0379
            },
        }

        retail_dict = {
            "num_samples": 1000,
            "pricecap": 1 * 1.25,
            # price cap of the retail agent has to be price cap of the DSO agent multiplies retail rate
            "Q_max": 14875000,
            "maxPuLoading": 1.5,
            "windowLength": 48,
            'OperatingPeriod': 24 * 60,
            'timeStep': 1,
            'Tamb': 30,
            'delta_T_TO_init': 25,
            'delta_T_W_init': 25,
            'BP': 100000,
            'toc_A': 1,
            'toc_B': 1,
            'Base_Year': 180000 / 8760,
            'P_Rated': 2.5e6,
            'NLL_rate': 0.3,
            'LL_rate': 1.0,
            'Sec_V': 69000,
            'TOU_TOR': 1.25 * 60,
            'TOU_GR': 5,
            'Oil_n': 0.8,
            'Wind_m': 0.8,
            'delta_T_TOR': 55,
            'delta_T_ave_wind_R': 65,
            'distribution_charge_rate': 0.04
        }
        # instantiate DSO agent
        DSO = DSOMarket(dso_dict, 'www')

        # instantiate Retail agent
        market = RetailMarket(retail_dict, "retail_1")

        # Retail agent initializes the DA retail market
        market.clean_bids_DA()

        # Retail agent collects DA bids from DERs
        buyer_bid_1 = [[[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]]]
        market.curve_aggregator_DA('Buyer', buyer_bid_1, 'abc')

        buyer_bid_2 = [[[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]]]
        market.curve_aggregator_DA('Buyer', buyer_bid_2, 'def')

        buyer_bid_3 = [[[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]]]
        market.curve_aggregator_DA('Buyer', buyer_bid_3, 'ghi')

        buyer_bid_4 = [[[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]]]
        market.curve_aggregator_DA('Buyer', buyer_bid_4, 'jkl')

        buyer_bid_5 = [[[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]],
                       [[-5.0, 0.19751947247066967], [0, 0.1505365976142517], [0, 0.11320393929262458],
                        [50.0, 0.06622106443620661]]]
        market.curve_aggregator_DA('Buyer', buyer_bid_5, 'mno')

        buyer_bid_6 = [[[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]],
                       [[40.8586259999999984, 0.0841402434079265], [50.0, 0.056556325208806844]]]
        market.curve_aggregator_DA('Buyer', buyer_bid_6, 'xsf')

        buyer_bid_7 = [[[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[500, 0.25], [500, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[800, 0.25], [800, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]],
                       [[900, 0.25], [900, 0.1]]]
        market.curve_aggregator_DA('Buyer', buyer_bid_7, 'sdf')

        # DSO agent initializes the DA trial wholesale clearing
        DSO.clean_bids_DA()
        DSO.update_wholesale_node_curve()

        # Current time
        hour_of_day = 8
        day_of_week = 4

        # Retail agent send aggregated DA substation demand curve to DSO agent

        market.curve_buyer_DA[8].quantities = market.curve_buyer_DA[8].quantities * (
                DSO.num_of_customers * DSO.customer_count_mix_residential / DSO.number_of_gld_homes) + 4552612.0
        market.curve_buyer_DA[0].quantities = market.curve_buyer_DA[0].quantities * (
                DSO.num_of_customers * DSO.customer_count_mix_residential / DSO.number_of_gld_homes) + 9552612.0

        DSO.curve_aggregator_DSO_DA(market.curve_buyer_DA, DSO.DSO_Q_max)

        plt.plot(market.curve_buyer_DA[0].quantities, market.curve_buyer_DA[0].prices,
                 label='Aggregated demand curve before preprocessing')
        plt.plot(DSO.curve_DSO_DA[0].quantities, DSO.curve_DSO_DA[0].prices,
                 label='Aggregated demand curve at DSO level')
        plt.plot(DSO.curve_ws_node[day_of_week][hour_of_day].quantities,
                 DSO.curve_ws_node[day_of_week][hour_of_day].prices, label='wholesale node supply curve')
        plt.xlabel('Quantity')
        plt.ylabel('Price')
        plt.legend(loc='best')
        plt.title('DSO DA Market hour 8 week 4')
        plt.show()

        # DSO agent conducts DA trial wholesale node clearing to determine the RT wholesale cleared price
        DSO.set_Pwclear_DA(hour_of_day, day_of_week)

        # Wholesale DA cleared results
        print("Wholesale trial cleared price: ", str(DSO.Pwclear_DA))
        print("Wholesale trial cleared quantity: ", str(DSO.trial_cleared_quantity_DA))
        print("Wholesale trial clear type: ", str(DSO.trial_clear_type_DA))

        # DSO agent generate the DA substation supply curve and passed it to retail market agent
        market.curve_seller_DA = DSO.substation_supply_curve_DA(market)

        # Retail agent clear the DA market
        market.clear_market_DA(DSO.transformer_degradation, market.Q_max)

        # Retail DA cleared results
        print("Retail cleared price:", market.cleared_price_DA)
        print("Retail cleared quantity:", market.cleared_quantity_DA)
        print("Retail clear type:", market.clear_type_DA)

    # test real-time portion
    test_dso_clearing_RT()
    # test day-ahead portion
    # test_dso_clearing_DA()


if __name__ == "__main__":
    test()
