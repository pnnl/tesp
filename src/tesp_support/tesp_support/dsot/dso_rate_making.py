# Copyright (C) 2021-2024 Battelle Memorial Institute
# See LICENSE file at https://github.com/pnnl/tesp
# file: DSO_rate_making.py
"""
@author: reev057
"""
import json
import os
import sys
from os.path import dirname, abspath

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt #SA
import datetime #SA
from pathlib import Path  #SA

# sys.path.insert(0, dirname(abspath(__file__)))

from .plots import load_da_retail_price, customer_meta_data, load_json, load_agent_data, \
    load_system_data, get_date, tic, toc, load_retail_data, load_ames_data, load_gen_data, load_indust_data


def read_meters(metadata, dir_path, folder_prefix, dso_num,
                day_range, SF, dso_data_path, rate_scenario=None):
    """ Determines the total energy consumed and max power consumption for all meters within a
    DSO for a series of days. Also collects information on day ahead and real time quantities
    consumed by transactive customers. Creates summation of these statistics by customer class.
    Args:
        metadata (dict): metadata structure for the DSO to be analyzed
        dir_path (str): directory path for the case to be analyzed
        folder_prefix (str): prefix of GLD folder name (e.g. '\TE_base_s')
        dso_num (str): number of the DSO folder to be opened
        day_range (list): range of days to be summed (for example a month).
        SF (float): Scaling factor to scale GLD results to TSO scale (e.g. 1743)
        dso_data_path (str): A str specifying the directory in which the time-of-use rate
        rate_scenario (str): A str specifying the rate scenario under investigation (e.g.
        flat, time-of-use or TOU, subscription, or transactive), defaults to None.
    Returns:
        meter_df: dataframe of energy consumption and max 15 minute power consumption for each month and total
        energysum_df: dataframe of energy consumption summations by customer class (residential, commercial, and industrial)
        saves the two dataframe above to an h5 file in the dir_path
        """

    # Load in bulk industrial loads
    case_config = load_json(dir_path, 'generate_case_config.json')
    # industrial_file = os.path.join("../" + dso_data_path, case_config['indLoad'][5].split('/')[-1])
    industrial_file = os.path.join(dso_data_path, case_config['indLoad'][5].split('/')[-1]) #SA
    indust_df = load_indust_data(industrial_file, day_range)

    # Load in necessary data for the defined rate scenario
    if (rate_scenario in ["time-of-use", "TOU"]):
        # Load time-of-use rate parameters
        # tou_params = load_json(os.path.join("../" + dso_data_path), "time_of_use_parameters.json", False)
        tou_params = load_json(dso_data_path, "time_of_use_parameters.json", False) #SA

        # Create a mapping between month number and month abbreviation
        month_num_to_abbrev = {
            1: "Jan",
            2: "Feb",
            3: "Mar",
            4: "Apr",
            5: "May",
            6: "Jun",
            7: "Jul",
            8: "Aug",
            9: "Sep",
            10: "Oct",
            11: "Nov",
            12: "Dec",
        }

        # Identify the month name
        month_name = month_num_to_abbrev[
            get_date(dir_path, dso_num, day_range[0]).month
        ]

    # Create empty dataframe structure for all meters.
    meter = []
    variable = []
    month = []

    fixed_variable_list = ['kw-hr', 'max_kw', 'avg_load', 'load_factor']
    for each in metadata['billingmeters']:
        for var in fixed_variable_list:
            meter.append(each)
            variable.append(var)
            month.append(0)

        # Add consumption during time-of-use periods, if applicable
        if rate_scenario in ["time-of-use", "TOU"]:
            for k in tou_params["DSO_" + dso_num][month_name]["periods"].keys():
                meter.append(each)
                variable.append(k + "_kwh")
                month.append(0)

    meter_df = pd.DataFrame(month,
                            index=[meter, variable],
                            columns=['sum'])

    # Create dataframe for transactive customer data.
    trans = []
    variable = []
    month = []

    dynamic_variable_list = ['DA_Q', 'DA_cost', 'RT_Q', 'RT_cost', 'Congestion_Q', 'Congestion_cost']
    if rate_scenario == "transactive":
        dynamic_variable_list.append("DA_capacity_charge")
        dynamic_variable_list.append("RT_capacity_charge")
    for each in metadata['billingmeters']:
        # if metadata['billingmeters'][each]['cust_participating']:
        for var in dynamic_variable_list:
            trans.append(each)
            variable.append(var)
            month.append(0)
    for var in dynamic_variable_list:
        trans.append('Industrial')
        variable.append(var)
        month.append(0)

    trans_df = pd.DataFrame(month,
                            index=[trans, variable],
                            columns=['sum'])

    # Create empty dataframe structure for total energy summation
    month = []
    variable = []
    loads = []
    loadtype = ['residential', 'commercial', 'industrial', 'total']
    load_list = ['kw-hr', 'demand_quantity', 'da_q', 'rt_q', 'congest_$', 'congest_q']

    for each in loadtype:
        for var in load_list:
            loads.append(each)
            variable.append(var)
            month.append(0)
        if each == 'total':
            loads.append(each)
            variable.append('dist_loss_$')
            month.append(0)
            loads.append(each)
            variable.append('dist_loss_q')
            month.append(0)
        
        # Add consumtpion during time-of-use periods, if applicable
        if rate_scenario in ["time-of-use", "TOU"]:
            for k in tou_params["DSO_" + dso_num][month_name]["periods"].keys():
                loads.append(each)
                variable.append(k + "_kwh")
                month.append(0)

    energysum_df = pd.DataFrame(month,
                                index=[loads, variable],
                                columns=['sum'])

    # load meter data for each day
    for day in day_range:
        # Label columns of data frame by actual calendar date (not simulation day)
        date = get_date(dir_path, dso_num, str(day))
        day_name = date.strftime("%m-%d")
        meter_df[day_name] = [0] * len(meter_df)
        trans_df[day_name] = [0] * len(trans_df)
        energysum_df[day_name] = [0] * len(energysum_df)

        # Load in transactive customer Q data, real-time price data, and DA cleared price
        filename = dir_path + '/DSO_' + dso_num + '/Retail_Quantities.h5'
        cust_trans_df = pd.read_hdf(filename, key='/index' + str(day), mode='r')
        # DSO agent retail values are used for congestion and AMES price LMPs used for quantity billing.
        RT_price_df = load_ames_data(dir_path, range(int(day), int(day) + 1))
        RT_retail_df, RT_bid_df = load_agent_data(dir_path, '/DSO_', dso_num, str(day), 'retail_market')
        RT_retail_df = RT_retail_df.droplevel(level=1)
        DA_price_df = load_gen_data(dir_path, 'da_lmp', range(int(day), int(day) + 1))
        DA_price_df = DA_price_df.unstack(level=1)
        DA_price_df.columns = DA_price_df.columns.droplevel()
        DA_retail_df = load_da_retail_price(dir_path, '/DSO_', dso_num, str(day))
        # Load meter data
        substation_meta_df, substation_data_df = load_system_data(dir_path, folder_prefix, dso_num, str(day), 'substation')
        substation_data_df = substation_data_df.set_index(['time'])

        meter_meta_df, meter_data_df = load_system_data(dir_path, folder_prefix, dso_num, str(day), 'billing_meter')
        meter_data_df['date'] = meter_data_df['date'].str.replace('CDT', '', regex=True)
        meter_data_df['date'] = meter_data_df['date'].str.replace('CST', '', regex=True)
        meter_data_df['date'] = pd.to_datetime(meter_data_df['date'])  #, infer_datetime_format=True)
        meter_data_df = meter_data_df.set_index(['time', 'name'])
        RThourprice = RT_price_df[' LMP' + dso_num].resample('h').mean() / 1000
        RThourcongestionprice = RT_retail_df['congestion_surcharge_RT'].resample('h').mean() / 1000
        RThourcleartype = RT_retail_df['clear_type_rt'].resample('h').mean() / 1000
        for each in metadata['billingmeters']:
            # Calculate standard customer energy consumption metrics used for all customers (including baseline)
            # temp = meter_data_df[meter_data_df['name'].str.contains(each)]
            temp = meter_data_df.xs(each, level=1)[['real_power_avg', 'date']]
            meter_df.loc[(each, 'kw-hr'), day_name] = temp.loc[:, 'real_power_avg'].sum() / 1000 / 12
            meter_df.loc[(each, 'avg_load'), day_name] = temp.loc[:, 'real_power_avg'].mean() / 1000
            # TODO: changed from fixed window to moving window.  Need to check if this is OK.
            # find average max power over a 15 minute moving window (=3 * 5 minute intervals).
            windowsize = 3
            max_kw = temp['real_power_avg'].rolling(window=windowsize).mean().max() / 1000
            meter_df.loc[(each, 'max_kw'), day_name] = max(meter_df.loc[(each, 'max_kw'), day_name], max_kw)
            if meter_df.loc[(each, 'max_kw'), day_name] != 0:
                meter_df.loc[(each, 'load_factor'), day_name] = meter_df.loc[(each, 'avg_load'), day_name] / \
                                                                meter_df.loc[(each, 'max_kw'), day_name]
            else:
                meter_df.loc[(each, 'load_factor'), day_name] = 0
            
            # Calculate each consumer's time-of-use-related consumption metrics, if applicable
            if rate_scenario in ["time-of-use", "TOU"]:
                for k in tou_params["DSO_" + dso_num][month_name]["periods"].keys():
                    for t in range(len(tou_params["DSO_" + dso_num][month_name]["periods"][k]["hour_start"])):
                        meter_df.loc[(each, k + "_kwh"), day_name] += (
                            temp.loc[
                                (300 * 12 * (24 * (day - 1)
                                        + tou_params["DSO_" + dso_num][month_name]["periods"][k]["hour_start"][t]
                                    )):
                                (300 * 12 * (24 * (day - 1)
                                        + tou_params["DSO_" + dso_num][month_name]["periods"][k]["hour_end"][t]
                                    ) - 1),
                                "real_power_avg",
                            ].sum()
                            / 1000
                            / 12
                        )
                        if tou_params["DSO_" + dso_num][month_name]["periods"][k]["hour_start"][t] == 0:
                            meter_df.loc[(each, k + "_kwh"), day_name] += (
                                temp.loc[300 * 12 * 24 * day, "real_power_avg"]
                                / 1000
                                / 12
                            )

            # Calculate transactive customer energy consumption metrics
            temp2 = cust_trans_df[cust_trans_df.meter == each]
            trans_df.loc[(each, 'DA_Q'), day_name] = temp2.loc[:, 'total_cleared_quantity'].sum()
            trans_df.loc[(each, 'RT_Q'), day_name] = meter_df.loc[(each, 'kw-hr'), day_name] - \
                                                     trans_df.loc[(each, 'DA_Q'), day_name]
            # TODO:  Need to interpolate day ahead Q to make RT summation every
            #  5 minutes rather than one hour average
            RTonehour = temp.set_index('date').resample('h').mean() / 1000
            trans_df.loc[(each, 'DA_cost'), day_name] = (temp2['total_cleared_quantity'] *
                                                         DA_price_df['da_lmp' + dso_num] / 1000).sum()
            Real_time_purchase = (RTonehour['real_power_avg'] - temp2['total_cleared_quantity']) * RThourprice
            trans_df.loc[(each, 'RT_cost'), day_name] = Real_time_purchase.sum()
            #  Calculate Congestion Quantities and costs for each customer
            trans_df.loc[(each, 'Congestion_cost'), day_name] = (temp2['total_cleared_quantity'] *
                                                                 DA_retail_df['congestion_surcharge_DA']).sum() + \
                                                                ((RTonehour['real_power_avg'] - temp2[
                                                                    'total_cleared_quantity']) * RThourcongestionprice).sum()
            # TODO: Need to check or verify that clear_type is never 2 or 3 (inefficient or failure)...
            trans_df.loc[(each, 'Congestion_Q'), day_name] = (temp2['total_cleared_quantity'] *
                                                              DA_retail_df['clear_type_da']).sum() + \
                                                             ((RTonehour['real_power_avg'] - temp2[
                                                                 'total_cleared_quantity']) * RThourcleartype).sum()

            # Calculate the transactive capacity charge components, if applicable
            # TODO: Incorporate dynamic capital costs, likely following a similar 
            # format to that implemented for the DA and RT energy charges
            """
            if rate_scenario == "transactive":
                trans_df.loc[(each, "DA_capacity_charge"), day_name] = 0
                trans_df.loc[(each, "RT_capacity_charge"), day_name] = 0
            """

        # Calculate total energy consumption for each customer class (aka load type)
        for each in metadata['billingmeters']:
            for load in loadtype:
                if metadata['billingmeters'][each]['tariff_class'] == load:
                    energysum_df.loc[(load, 'kw-hr'), day_name] += meter_df.loc[(each, 'kw-hr'), day_name] * SF
                    if metadata['billingmeters'][each]['cust_participating']:
                        energysum_df.loc[(load, 'da_q'), day_name] += trans_df.loc[(each, 'DA_Q'), day_name] * SF
                        energysum_df.loc[(load, 'rt_q'), day_name] += trans_df.loc[(each, 'RT_Q'), day_name] * SF
                        energysum_df.loc[(load, 'congest_$'), day_name] += trans_df.loc[
                                                                               (each, 'Congestion_Q'), day_name] * SF
                        energysum_df.loc[(load, 'congest_q'), day_name] += trans_df.loc[
                                                                               (each, 'Congestion_cost'), day_name] * SF
                    else:
                        energysum_df.loc[(load, 'demand_quantity'), day_name] += meter_df.loc[
                                                                                     (each, 'max_kw'), day_name] * SF
                    
                    # Calculate the time-of-use-related metrics, if applicable
                    if rate_scenario in ["time-of-use", "TOU"]:
                        for k in tou_params["DSO_" + dso_num][month_name]["periods"].keys():
                            energysum_df.loc[(load, k + "_kwh"), day_name] += (
                                meter_df.loc[(each, k + "_kwh"), day_name] * SF
                            )

        # Break the streetlights out into a separate category for reporting and verification purposes
        # energysum_df.loc[('street_lights', 'kw-hr'), :] = energysum_df.loc[('industrial', 'kw-hr'), :]
        # energysum_df.loc[('street_lights', 'max_kw'), :] = energysum_df.loc[('industrial', 'max_kw'), :]

        # Load in bulk industrial load for day in question:
        start_time = (day - 1) * 300 * 288
        end_time = start_time + 300 * 287
        # TODO: Need to verify MW-kW conversion?
        energysum_df.loc[('industrial', 'kw-hr'), day_name] += \
            indust_df.loc[start_time:end_time, 'Bus' + dso_num].sum() / 12 * 1000
        energysum_df.loc[('industrial', 'demand_quantity'), day_name] += \
            indust_df.loc[start_time:end_time, 'Bus' + dso_num].rolling(window=windowsize).mean().max() * 1000
        dso_losses = (substation_data_df['real_power_avg'] - meter_data_df['real_power_avg'].
                      groupby(level=0).sum()) / 1000 / 12 * SF
        energysum_df.loc[('total', 'dist_loss_$'), day_name] += (
                    dso_losses * RT_price_df[' LMP' + dso_num].values / 1000).sum()
        energysum_df.loc[('total', 'dist_loss_q'), day_name] += dso_losses.sum()

        # Calculate the time-of-use-related metrics, if applicable
        if rate_scenario in ["time-of-use", "TOU"]:
            for k in tou_params["DSO_" + dso_num][month_name]["periods"].keys():
                num_hours = 0
                for i in range(
                        len(tou_params["DSO_" + dso_num][month_name]["periods"][k]["hour_start"])):
                    num_hours += (
                        tou_params["DSO_" + dso_num][month_name]["periods"][k]["hour_end"][i]
                        - tou_params["DSO_" + dso_num][month_name]["periods"][k]["hour_start"][i]
                    )
                energysum_df.loc[("industrial", k + "_kwh"), day_name] += (
                    indust_df.loc[start_time:end_time, "Bus" + dso_num].sum()
                    / 12 * 1000 * num_hours / 24
                )

    # Create totals for energy metrics
    energysum_metrics = ['kw-hr', 'demand_quantity', 'da_q', 'rt_q', 'congest_$', 'congest_q']
    if rate_scenario in ["time-of-use", "TOU"]:
        for k in tou_params["DSO_" + dso_num][month_name]["periods"].keys():
            energysum_metrics.append(k + "_kwh")
    for item in energysum_metrics:
        for load in ['residential', 'commercial', 'industrial']:
            energysum_df.loc[('total', item), :] += energysum_df.loc[(load, item), :]

    # Sum the total power consumption for all days
    meter_df.loc[(slice(None), 'kw-hr'), ['sum']] = \
        meter_df.loc[(slice(None), 'kw-hr'), meter_df.columns[~meter_df.columns.isin(['sum'])]].sum(axis=1)
    meter_df.loc[(slice(None), 'max_kw'), ['sum']] = \
        meter_df.loc[(slice(None), 'max_kw'), meter_df.columns[~meter_df.columns.isin(['sum'])]].max(axis=1)
    meter_df.loc[(slice(None), 'avg_load'), ['sum']] = \
        meter_df.loc[(slice(None), 'avg_load'), meter_df.columns[~meter_df.columns.isin(['sum'])]].mean(axis=1)

    for each in metadata['billingmeters']:
        if meter_df.loc[(each, 'max_kw'), 'sum'] != 0:
            meter_df.loc[(each, 'load_factor'), 'sum'] = meter_df.loc[(each, 'avg_load'), 'sum'] / \
                                                         meter_df.loc[(each, 'max_kw'), 'sum']
        else:
            meter_df.loc[(each, 'load_factor'), 'sum'] = 0
    
    if rate_scenario in ["time-of-use", "TOU"]:
        for k in tou_params["DSO_" + dso_num][month_name]["periods"].keys():
            meter_df.loc[(slice(None), k + "_kwh"), ["sum"]] = meter_df.loc[
                (slice(None), k + "_kwh"),
                meter_df.columns[~meter_df.columns.isin(["sum"])],
            ].sum(axis=1)

    trans_df.loc[:, ['sum']] = \
        trans_df.loc[:, trans_df.columns[~trans_df.columns.str.contains('sum')]].sum(axis=1)

    # Sum all days to create total for the month.
    energysum_df['sum'] = \
        energysum_df.loc[:, meter_df.columns[~meter_df.columns.str.contains('sum')]].sum(axis=1)
    # Need to correct demand quantity to be the max for the month and not the sum of each day of the month.
    energysum_df.loc[(slice(None), 'demand_quantity'), ['sum']] = \
        energysum_df.loc[(slice(None), 'demand_quantity'),
                         energysum_df.columns[~energysum_df.columns.str.contains('sum')]].max(axis=1)
    # Save summary data to h5 file in folder where meter data came from (dir_path)
    # os.chdir(dir_path + folder_prefix + dso_num)
    save_path = dir_path + folder_prefix + dso_num
    meter_df.to_hdf(save_path + '/energy_metrics_data.h5', key='energy_data')
    energysum_df.to_hdf(save_path + '/energy_metrics_data.h5', key='energy_sums')
    trans_df.to_hdf(save_path + '/transactive_metrics_data.h5', key='trans_data')

    return meter_df, energysum_df


def annual_energy(month_list, folder_prefix, dso_num, metadata):
    """ Creates a dataframe of monthly energy consumption values and annual sum based on monthly h5 files.
    Args:
        month_list (list): list of lists.  Each sub list has month name (str), directory path (str)
        folder_prefix (str): prefix of GLD folder name (e.g. '/TE_base_s')
        dso_num (str): number of the DSO folder to be opened
        metadata (dict): metadata of GridLAB-D model entities
    Returns:
        year_meter_df: dataframe of energy consumption and max 15 minute power consumption for each month and total
        year_energysum_df: dataframe of energy consumption summations by customer class (res., commercial, and indust)
        """

    for i in range(len(month_list)):
        filename = (month_list[i][1] + folder_prefix + dso_num + '/energy_metrics_data.h5')
        trans_file = (month_list[i][1] + folder_prefix + dso_num + '/transactive_metrics_data.h5')
        meter_df = pd.read_hdf(filename, key='energy_data', mode='r')
        energysum_df = pd.read_hdf(filename, key='energy_sums', mode='r')
        trans_df = pd.read_hdf(trans_file, key='trans_data', mode='r')

        if i == 0:
            year_meter_df = meter_df[['sum']]
            year_meter_df = year_meter_df.rename(columns={'sum': month_list[i][0]})
            year_energysum_df = energysum_df[['sum']]
            year_energysum_df = year_energysum_df.rename(columns={'sum': month_list[i][0]})
            year_trans_sum_df = trans_df[['sum']]
            year_trans_sum_df = year_trans_sum_df.rename(columns={'sum': month_list[i][0]})
        else:
            year_meter_df[month_list[i][0]] = meter_df[['sum']]
            year_energysum_df[month_list[i][0]] = energysum_df[['sum']]
            year_trans_sum_df[month_list[i][0]] = trans_df[['sum']]

    year_meter_df['sum'] = year_meter_df.sum(axis=1)
    year_energysum_df['sum'] = year_energysum_df.sum(axis=1)
    year_trans_sum_df['sum'] = year_trans_sum_df.sum(axis=1)

    year_meter_df.loc[(slice(None), 'max_kw'), ['sum']] = \
        year_meter_df.loc[(slice(None), 'max_kw'),
                          year_meter_df.columns[~year_meter_df.columns.str.contains('sum')]].max(axis=1)
    year_meter_df.loc[(slice(None), 'avg_load'), ['sum']] = \
        year_meter_df.loc[(slice(None), 'avg_load'),
                          year_meter_df.columns[~year_meter_df.columns.str.contains('sum')]].mean(axis=1)
    for each in metadata['billingmeters']:
        if year_meter_df.loc[(each, 'max_kw'), 'sum'] != 0:
            year_meter_df.loc[(each, 'load_factor'), 'sum'] = \
                year_meter_df.loc[(each, 'avg_load'), 'sum'] / year_meter_df.loc[(each, 'max_kw'), 'sum']
        else:
            year_meter_df.loc[(each, 'load_factor'), 'sum'] = 0

    return year_meter_df, year_energysum_df, year_trans_sum_df


def create_demand_profiles_for_each_meter(
    dir_path,
    dso_num,
    day_range,
    save=False,
):
    """Creates a pandas DataFrame that contains hourly time-series data for each meter 
    in a DSO. The resultant DataFrame can be saved to a .h5 file if desired.
    Arguments:
        dir_path (str): Contains file path of daily power and voltage information for 
        each meter in five-minute time steps.
        dso_num (int): The number of a valid substation in the system model.
        day_range (list): List of day numbers in a month to be considered.
        save (bool): Indicates whether the output data should be saved in a .h5
        file. If True, data is saved to the same location as what is provided in 
        'dir_path'.
    Returns:
        demand_df (pandas.DataFrame): Monthly hourly demand data for each meter.
    """
    # Iterate through the days to access the demand data
    demand_dict = {}
    for day in day_range:
        # Load the meter data from the specified day
        _, meter_data_df = load_system_data(
            dir_path, "/Substation_", str(dso_num), str(day), "billing_meter"
        )
        meter_data_df["date"] = meter_data_df["date"].str.replace("CST", "", regex=True)
        meter_data_df["date"] = meter_data_df["date"].str.replace("CDT", "", regex=True)
        meter_data_df["date"] = pd.to_datetime(meter_data_df["date"])
        meter_data_df = meter_data_df.set_index(["time", "name"])

        # Identify the start and end indices, for use in the DataFrame
        if day == day_range[0]:
            start_index = meter_data_df["date"].iloc[0].date()
        if day == day_range[-1]:
            end_index = meter_data_df["date"].iloc[-1].date()

        # Distribute demand data from meter_data_df to demand_df
        for meter in meter_data_df.index.get_level_values("name").unique():
            if day == day_range[0]:
                demand_dict[meter] = list(
                    meter_data_df.loc[
                        meter_data_df.index.get_level_values("name") == meter,
                        "real_power_avg",
                    ].values
                )
            else:
                demand_dict[meter].extend(
                    list(
                        meter_data_df.loc[
                            meter_data_df.index.get_level_values("name") == meter,
                            "real_power_avg",
                        ].values
                    )
                )

    # Identify the timestamp index that will be used in the time-series demand DataFrame
    index = pd.date_range(
        start=start_index,
        end=end_index,
        freq="5min",
        inclusive="left",
    )
    # For some reason had another day in November
    if not (len(index) == len(demand_dict[meter])):
        index = pd.date_range(
            start=start_index,
            end=(end_index + pd.Timedelta(days=1)),
            freq="5min",
            inclusive="left",
        )

    # for debug
    # print(f"dso_num {dso_num}, index {len(index)}, demand_dict {len(demand_dict[meter])}", flush=True)
    # print(f"dso_num {dso_num}, start-> {start_index}, end-> {end_index}", flush=True)
    # for key, value in demand_dict.items():
    #     print(f"dso_num {dso_num}, {key} {len(value)}", flush=True)

    # Create DataFrame from demand_dict
    demand_df = pd.DataFrame.from_dict(demand_dict)
    demand_df.set_index(index, inplace=True)

    # Convert to an hourly profile
    demand_df = demand_df.resample("h").sum().div(1000).div(12)

    # Save the demand data, if specified
    if save:
        demand_df.to_hdf(
            os.path.join(
                dir_path,
                "Substation_" + str(dso_num),
                "Substation_" + str(dso_num) + "_demand_by_meter.h5",
            ),
            key="demand",
            mode="w",
        )

    # Return the monthly hourly demand data for each meter
    return demand_df


def create_baseline_demand_profiles_for_each_meter(
    demand_df,
    dso_num,
    type_of_baseline,
    save=False,
    save_path=None,
):
    """Creates a pandas DataFrame that contains hourly time-series data for each meter 
    in a DSO. The data in this DataFrame is configured to be a baseline demand profile, 
    determined according to a specified metric. The resultant DataFrame can be saved to 
    a .h5 file if desired.
    Arguments:
        demand_df (pandas.DataFrame): Monthly hourly demand data for each meter.
        dso_num (int): The number of a valid substation in the system model.
        type_of_baseline (str): The type of baseline demand that should be considered. 
        There are four types of baselines supported by this function: 'daily',
        'day_of_week', 'weekdays_and_weekends', and 'monthly'.
        save (bool): Indicates whether the output data should be saved in a .h5
        file. If True, data is saved to the location specified by 'save_path'.
        save_path (str): File path that indicates where the resultant baseline demand 
        profile should be saved, if allowed by 'save'.
    Returns:
        bl_demand_df (pandas.DataFrame): Monthly hourly baseline demand data for each 
        meter.
    """

    # Establish the day range
    day_range = list(range(demand_df.index[0].day, demand_df.index[-1].day + 1))

    # Establish the month
    month = demand_df.index[0].month

    # Establish the year
    year = demand_df.index[0].year

    # Determine the type of demand baseline to create based on type_of_baseline
    type_of_baseline = type_of_baseline.lower()
    if type_of_baseline == "daily":
        # Establish the baseline to be the demand profile for each meter
        bl_demand_df = demand_df.copy(deep=True)
    elif type_of_baseline == "days_of_week":
        # Find the average demand for each meter by day of the week and hour
        demand_data_by_weekday_and_hour = demand_df.groupby(
            [demand_df.index.dayofweek, demand_df.index.hour]
        ).mean()

        # Identify the days of the week for the first and last days of the month
        first_day_of_month = pd.to_datetime(
            str(month) + "/" + str(day_range[0]) + "/" + str(year)
        ).dayofweek
        last_day_of_month = pd.to_datetime(
            str(month) + "/" + str(day_range[-1]) + "/" + str(year)
        ).dayofweek

        # Identify the number of full weeks, Monday through Sunday
        num_full_weeks = int(
            (len(day_range) - (7 - first_day_of_month) - (1 + last_day_of_month)) / 7
        )

        # Create the baseline demand data profile
        bl_demand_data = demand_data_by_weekday_and_hour.loc[
            first_day_of_month:6
        ].values.tolist()
        for w in range(num_full_weeks):
            bl_demand_data.extend(demand_data_by_weekday_and_hour.values.tolist())
        bl_demand_data.extend(
            demand_data_by_weekday_and_hour.loc[0:last_day_of_month].values.tolist()
        )

        # Create the baseline demand DataFrame
        bl_demand_df = pd.DataFrame(
            data=bl_demand_data,
            columns=demand_data_by_weekday_and_hour.columns.tolist(),
        )
        bl_demand_df.set_index(demand_df.index, inplace=True)
    elif type_of_baseline == "weekdays_and_weekends":
        # Find the average demand for each meter by weekday/weekend and hour
        demand_data_by_weekday_and_hour = demand_df.groupby(
            [
                np.where(demand_df.index.dayofweek < 5, 0, 1),
                demand_df.index.hour,
            ]
        ).mean()

        # Identify the days of the week for the first and last days of the month
        first_day_of_month = pd.to_datetime(
            str(month) + "/" + str(day_range[0]) + "/" + str(year)
        ).dayofweek
        last_day_of_month = pd.to_datetime(
            str(month) + "/" + str(day_range[-1]) + "/" + str(year)
        ).dayofweek

        # Identify the number of full weeks, Monday through Sunday
        num_full_weeks = int(
            (len(day_range) - (7 - first_day_of_month) - (1 + last_day_of_month)) / 7
        )

        # Create the baseline demand data profile
        bl_demand_data = []
        if (7 - first_day_of_month) > 2:
            for d in range(7 - first_day_of_month - 2):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[0].values.tolist()
                )
            for d in range(2):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[1].values.tolist()
                )
        else:
            for d in range(7 - first_day_of_month):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[1].values.tolist()
                )
        for w in range(num_full_weeks):
            for d in range(5):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[0].values.tolist()
                )
            for d in range(2):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[1].values.tolist()
                )
        if last_day_of_month < 5:
            for d in range(last_day_of_month + 1):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[0].values.tolist()
                )
        else:
            for d in range(5):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[0].values.tolist()
                )
            for d in range(last_day_of_month - 4):
                bl_demand_data.extend(
                    demand_data_by_weekday_and_hour.loc[1].values.tolist()
                )

        # Create the baseline demand DataFrame
        bl_demand_df = pd.DataFrame(
            data=bl_demand_data,
            columns=demand_data_by_weekday_and_hour.columns.tolist(),
        )
        bl_demand_df.set_index(demand_df.index, inplace=True)
    elif type_of_baseline == "monthly":
        # Find the average demand for each meter by hour
        demand_data_by_hour = demand_df.groupby([demand_df.index.hour]).mean()

        # Create the baseline demand data profile
        bl_demand_data = []
        for d in range(len(day_range)):
            bl_demand_data.extend(demand_data_by_hour.values.tolist())

        # Create the baseline demand DataFrame
        bl_demand_df = pd.DataFrame(
            data=bl_demand_data,
            columns=demand_data_by_hour.columns.tolist(),
        )
        bl_demand_df.set_index(demand_df.index, inplace=True)
    else:
        raise ValueError(
            "The provided baseline type is not valid. The allowed types are 'daily', "
            + "'day_of_week', 'weekdays_and_weekends', and 'monthly'. Please try again."
        )

    # Save the demand data, if specified
    if save and (save_path is not None):
        bl_demand_df.to_hdf(
            os.path.join(
                save_path,
                "Substation_" + str(dso_num),
                "Substation_" + str(dso_num) + "_baseline_demand_by_meter.h5",
            ),
            key="demand",
            mode="w",
        )

    # Return the monthly five-minute baseline demand data for each meter
    return bl_demand_df


#SA: helper function for base_connection charge START
def get_base_connection_charge(tariff, dso_num, tariff_class):
    return tariff["DSO_" + dso_num][tariff_class]["base_connection_charge"]
#SA helper function for base_connection charge END


def calculate_consumer_bills(
    case_path,
    base_path,
    metadata,
    meter_df,
    trans_df,
    energy_sum_df,
    tariff,
    dso_num,
    sf,
    num_ind_cust,
    rate_scenario,
    include_RT=True,
    bl_demand_df_multiplier=1.0,  #SA
    mult_case="time_varying",  #SA
    trans_volumetric_rate_for_sub=None,  #SA
    option_rates=None,  #SA: options -- {season: strike price in $/kWh}
):
    """Calculates the consumers' bills for the rate scenarios considered in #SA: options
    the Rates Analysis work.
    Args:
        case_path (str): A string specifying the directory path of the case being analyzed.
        base_path (str): A string specifying the directory path of the reference case (containing baseline demand).
        metadata (dict): A dictionary containing the metadata structure of the DSO.
        meter_df (pandas.DataFrame): DataFrame containing consumers' consumption information.
        trans_df (pandas.DataFrame): DataFrame containing consumers' transactive consumption
        information.
        energy_sum_df (pandas.DataFrame): DataFrame containing consumption information for 
        each consumer class.
        tariff (dict): A dictionary of pertinant tariff information. Includes information 
        for the volumetric rates (i.e., flat and time-of-use).
        dso_num (str): A string specifying the number of the DSo being considered.
        sf (float): Scaling factor to scale the GridLAB-D results to TSO scale.
        num_ind_cust (int): Number of industrial consumers.
        rate_scenario (str): A str specifying the rate scenario under investigation: flat,
        time-of-use, subscription, options, transactive, or dsot. #SA: options
        option_rates (dict): SA: options -- seasonal option strike prices, required #SA: options
        when rate_scenario is "options". #SA: options

    Returns:
        bill_df (pandas.DataFrame): DataFrame containing bill information for each meter.
        billsum_df (pandas.DataFrame): DataFrame containing bill information for each 
        load sector.
    """

    # Load in necessary data for the defined rate scenario
    if rate_scenario in ["time-of-use", "subscription", "options"]:  #SA: options
        tou_params = load_json(case_path, "time_of_use_parameters.json", False)

    # Specify the bill components that will be recorded
    bill_components = [
        "flat_energy_charge",
        "flat_demand_charge",
        "flat_fixed_charge",
        "flat_total_charge",
        "flat_energy_purchased",
        "flat_average_price",
    ]
    if rate_scenario == "time-of-use":
        bill_components.append("tou_energy_charge")
        bill_components.extend(
            [
                "tou_" + k + "_energy_charge"
                for k in tou_params["DSO_" + dso_num]["Jan"]["periods"].keys()
            ]
        )
        bill_components.append("tou_demand_charge")
        bill_components.append("tou_fixed_charge")
        bill_components.append("tou_total_charge")
        bill_components.extend(
            [
                "tou_" + k + "_energy_purchased"
                for k in tou_params["DSO_" + dso_num]["Jan"]["periods"].keys()
            ]
        )
        bill_components.append("tou_energy_purchased")
        bill_components.append("tou_average_price")
    elif rate_scenario == "subscription":
        bill_components.append("subscription_net_deviation_charge")
        bill_components.append("subscription_energy_charge")
        bill_components.extend(
            [
                "subscription_" + k + "_energy_charge"
                for k in tou_params["DSO_" + dso_num]["Jan"]["periods"].keys()
            ]
        )
        bill_components.append("subscription_demand_charge")
        bill_components.append("subscription_fixed_charge")
        bill_components.append("subscription_total_charge")
        bill_components.extend(
            [
                "subscription_" + k + "_energy_purchased"
                for k in tou_params["DSO_" + dso_num]["Jan"]["periods"].keys()
            ]
        )
        bill_components.append("subscription_energy_purchased")
        bill_components.append("subscription_average_price")
    #SA: options START -- option tariff bill components
    elif rate_scenario == "options":
        bill_components.append("option_market_charge")
        bill_components.append("option_payoff_credit")
        bill_components.append("option_fixed_charge")
        bill_components.append("option_total_charge")
        bill_components.append("option_energy_purchased")
        bill_components.append("option_baseline_energy")
        bill_components.append("option_average_price")
    #SA: options END
    elif rate_scenario == "transactive":
        bill_components.append("transactive_DA_energy_charge")
        bill_components.append("transactive_RT_energy_charge")
        #bill_components.append("transactive_DA_capacity_charge")
        #bill_components.append("transactive_RT_capacity_charge")
        bill_components.append("transactive_fixed_charge")
        bill_components.append("transactive_volumetric_charge")
        bill_components.append("transactive_total_charge")
        bill_components.append("transactive_energy_purchased")
        bill_components.append("transactive_average_price")
    elif rate_scenario == "dsot":
        bill_components.append("dsot_DA_energy_charge")
        bill_components.append("dsot_RT_energy_charge")
        bill_components.append("dsot_fixed_charge")
        bill_components.append("dsot_volumetric_charge")
        bill_components.append("dsot_total_charge")
        bill_components.append("dsot_energy_purchased")
        bill_components.append("dsot_average_price")

    # Create empty DataFrame for all consumer bills
    meters = []
    variable = []
    month = []
    for meter in metadata["billingmeters"]:
        for component in bill_components:
            meters.append(meter)
            variable.append(component)
            month.append(0)
    bill_df = pd.DataFrame(month, index=[meters, variable], columns=["sum"])

    # Create empty DataFrame for sectoral aggregations of consumers' bills
    loads = []
    variable = []
    month = []
    for load in ["residential", "commercial", "industrial", "total"]:
        for component in bill_components:
            loads.append(load)
            variable.append(component)
            month.append(0)
    billsum_df = pd.DataFrame(month, index=[loads, variable], columns=["sum"])

    # Specify price components that do not vary in time or by consumer type
    flat_rate = tariff["DSO_" + dso_num]["flat_rate"]
    #fixed_charge = tariff["DSO_" + dso_num]["base_connection_charge"] #SA: fixed charge is now based on tariff class
    trans_vol_charge = tariff["DSO_" + dso_num]["transactive_dist_rate"]
    trans_fixed_charge = tariff["DSO_" + dso_num]["transactive_connection_charge"]
    trans_retail_scale = tariff["DSO_" + dso_num]["transactive_LMP_multiplier"]
    
    # Cycle through each month for which there is energy data and calculate customer bill
    months = list(meter_df.columns[~meter_df.columns.str.contains("sum")])
    for m in months:
        # Initialize the DataFrames for each month
        bill_df[m] = [0.0] * len(bill_df)
        billsum_df[m] = [0.0] * len(billsum_df)

        if rate_scenario in ["subscription", "options"]:  #SA: options
            # Create a mapping between month name and month number
            month_map = {
                "Jan": "01",
                "Feb": "02",
                "Mar": "03",
                "Apr": "04",
                "May": "05",
                "Jun": "06",
                "Jul": "07",
                "Aug": "08",
                "Sep": "09",
                "Oct": "10",
                "Nov": "11",
                "Dec": "12",
            }

            # For the subscription and option rates, load the month's hourly #SA
            # baseline demand profile and the month's hourly demand profile #SA
            parent_path = os.path.dirname(case_path)  #SA
            fname = (
                "Substation_" + dso_num + "_baseline_demand_by_meter.h5"
                if mult_case == "time_varying"
                else "Substation_" + dso_num + "_baseline_demand_by_meter_" + mult_case + ".h5"
            ) #SA
            bl_demand_df = pd.read_hdf(
                os.path.join(
                    base_path,
                    [
                        p
                        for p in os.listdir(parent_path)  #SA
                        if len(p) > 10
                        if p[7:9] == month_map[m]
                    ][0],
                    "Substation_" + dso_num,
                    fname, #SA
                ),
                key="demand",
                mode="r",
            )
            #SA: Add a multiplier to the baseline demand
            bl_demand_df = bl_demand_df * float(bl_demand_df_multiplier) #SA

            demand_df = pd.read_hdf(
                os.path.join(
                    parent_path,  #SA
                    [
                        p
                        for p in os.listdir(parent_path)  #SA
                        if len(p) > 10
                        if p[7:9] == month_map[m]
                    ][0],
                    "Substation_" + dso_num,
                    "Substation_" + dso_num + "_demand_by_meter.h5",
                ),
                key="demand",
                mode="r",
            )

            # For the subscription and option rates, load in the annual DA LMP #SA
            # data and convert to $/kWh #SA
            da_lmp_stats = (
                    pd.read_csv(
                        os.path.join(case_path, "Annual_DA_LMP_Load_data.csv"), index_col=0
                    )
                    / 1000
            )

            #SA: options START -- hourly market price for this month
            time_keys = [str(t) for t in demand_df.index]
            market_price_m = (
                    da_lmp_stats.loc[time_keys, "da_lmp" + dso_num].to_numpy(float)
                    + da_lmp_stats.loc[time_keys, " Adder"].to_numpy(float)
                    + float(trans_volumetric_rate_for_sub or 0.0)
            )
            #SA: options END -- hourly market price for this month

        # Iterate through each consumer
        for each in metadata["billingmeters"]:
            #SA Class-specific base connection charge
            tariff_class = metadata["billingmeters"][each]["tariff_class"]  #SA
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)  #SA

            # Specify the demand charge based on the consumer's sector type
            demand_charge = tariff["DSO_" + dso_num][
                metadata["billingmeters"][each]["tariff_class"]
            ]["demand_charge"]
            
            # Determine bills for participating vs. non-participating consumers
            if metadata["billingmeters"][each]["cust_participating"]:
                if rate_scenario == "time-of-use":
                    # Calculate the consumer's energy charge under the time-of-use tariff
                    bill_df.loc[(each, "tou_energy_charge"), m] = sum(
                        tou_params["DSO_" + dso_num][m]["price"]
                        * tou_params["DSO_" + dso_num][m]["periods"][k]["ratio"]
                        * meter_df.loc[(each, k + "_kwh"), m]
                        for k in tou_params["DSO_" + dso_num][m]["periods"].keys()
                    )

                    # Calculate the consumer's tier credit (due to the declining block)
                    # rate, if the consumer is eligible
                    if metadata["billingmeters"][each]["tariff_class"] in [
                        "residential",
                        "commercial",
                        "industrial",
                    ]:
                        bill_df.loc[
                            (each, "tou_energy_charge"), m
                        ] += calculate_tier_credit(
                            dso_num,
                            metadata["billingmeters"][each]["tariff_class"],
                            tariff,
                            meter_df.loc[(each, "kw-hr"), m],
                        )

                    # Calculate the consumer's energy charge for each time-of-use period
                    for k in tou_params["DSO_" + dso_num][m]["periods"].keys():
                        bill_df.loc[(each, "tou_" + k + "_energy_charge"), m] = (
                            tou_params["DSO_" + dso_num][m]["price"]
                            * tou_params["DSO_" + dso_num][m]["periods"][k]["ratio"]
                            * meter_df.loc[(each, k + "_kwh"), m]
                        )

                    # Calculate the consumer's demand charge under the time-of-use tariff
                    bill_df.loc[(each, "tou_demand_charge"), m] = (
                        demand_charge * meter_df.loc[(each, "max_kw"), m]
                    )

                    # Calculate the consumer's fixed charge under the time-of-use tariff
                    bill_df.loc[(each, "tou_fixed_charge"), m] = fixed_charge

                    # Calculate the consumer's total bill under the time-of-use tariff
                    bill_df.loc[(each, "tou_total_charge"), m] = (
                        bill_df.loc[(each, "tou_energy_charge"), m]
                        + bill_df.loc[(each, "tou_demand_charge"), m]
                        + bill_df.loc[(each, "tou_fixed_charge"), m]
                    )

                    # Store the total energy purchased under the time-of-use tariff
                    bill_df.loc[(each, "tou_energy_purchased"), m] = meter_df.loc[
                        (each, "kw-hr"), m
                    ]

                    # Store the total energy purchased during each time-of-use period
                    for k in tou_params["DSO_" + dso_num][m]["periods"].keys():
                        bill_df.loc[
                            (each, "tou_" + k + "_energy_purchased"), m
                        ] = meter_df.loc[(each, k + "_kwh"), m]

                    # Calculate the average price under the time-of-use tariff
                    if meter_df.loc[(each, "kw-hr"), m] == 0:
                        bill_df.loc[(each, "tou_average_price"), m] = 0
                    else:
                        bill_df.loc[(each, "tou_average_price"), m] = (
                            bill_df.loc[(each, "tou_total_charge"), m]
                            / meter_df.loc[(each, "kw-hr"), m]
                        )
                elif rate_scenario == "subscription":
                    #SA: Calculate the consumer's net deviation charge under the
                    # subscription rate. Also, the transactive volumetric rate is added to the subscription net deviation charge
                    bill_df.loc[(each, "subscription_net_deviation_charge"), m] = sum(
                        (da_lmp_stats.loc[str(t), "da_lmp" + dso_num] +
                         da_lmp_stats.loc[str(t), " Adder"] + trans_volumetric_rate_for_sub)
                        * (demand_df.loc[t, each] - bl_demand_df.loc[t, each])
                        for t in demand_df.index
                    )
                    # TODO: also record net deviation energy net, plus, and minus

                    # Calculate the consumer's energy charge under the time-of-use rate
                    # associated with the subscription rate (this is for reporting by peak and off-peak
                    bill_df.loc[(each, "subscription_energy_charge"), m] = sum(
                        tou_params["DSO_" + dso_num][m]["price"]
                        * tou_params["DSO_" + dso_num][m]["periods"][k]["ratio"]
                        * sum(
                            bl_demand_df.loc[:, each]
                            .between_time(
                                str(
                                    tou_params["DSO_" + dso_num][m]["periods"][k][
                                        "hour_start"
                                    ][h]
                                )
                                + ":00",
                                str(
                                    tou_params["DSO_" + dso_num][m]["periods"][k][
                                        "hour_end"
                                    ][h]
                                )
                                + ":00"
                                if tou_params["DSO_" + dso_num][m]["periods"][k][
                                    "hour_end"
                                ][h]
                                != 24
                                else "0:00",
                                inclusive="left",
                            )
                            .sum()
                            for h in range(
                                len(
                                    tou_params["DSO_" + dso_num][m]["periods"][k][
                                        "hour_start"
                                    ]
                                )
                            )
                        )
                        for k in tou_params["DSO_" + dso_num][m]["periods"].keys()
                    ) + calculate_tier_credit(
                        dso_num,
                        metadata["billingmeters"][each]["tariff_class"],
                        tariff,
                        bl_demand_df.loc[:, each].sum(),
                    )

                    # Calculate the consumer's energy charge for each time-of-use period
                    for k in tou_params["DSO_" + dso_num][m]["periods"].keys():
                        bill_df.loc[(each, "subscription_" + k + "_energy_charge"), m] = (
                            tou_params["DSO_" + dso_num][m]["price"]
                            * tou_params["DSO_" + dso_num][m]["periods"][k]["ratio"]
                            * sum(
                                bl_demand_df.loc[:, each]
                                .between_time(
                                    str(
                                        tou_params["DSO_" + dso_num][m]["periods"][k][
                                            "hour_start"
                                        ][h]
                                    )
                                    + ":00",
                                    str(
                                        tou_params["DSO_" + dso_num][m]["periods"][k][
                                            "hour_end"
                                        ][h]
                                    )
                                    + ":00"
                                    if tou_params["DSO_" + dso_num][m]["periods"][k][
                                        "hour_end"
                                    ][h]
                                    != 24
                                    else "0:00",
                                    inclusive="left",
                                )
                                .sum()
                                for h in range(
                                    len(
                                        tou_params["DSO_" + dso_num][m]["periods"][k][
                                            "hour_start"
                                        ]
                                    )
                                )
                            )
                        )

                    # Calculate the consumer's demand charge under the subscription tariff
                    bill_df.loc[(each, "subscription_demand_charge"), m] = (
                        demand_charge * bl_demand_df.loc[:, each].max()
                    )

                    # Calculate the consumer's fixed charge under the subscription tariff
                    bill_df.loc[(each, "subscription_fixed_charge"), m] = fixed_charge

                    # Calculate the consumer's total bill under the subscription tariff
                    bill_df.loc[(each, "subscription_total_charge"), m] = (
                        bill_df.loc[(each, "subscription_net_deviation_charge"), m]
                        + bill_df.loc[(each, "subscription_energy_charge"), m]
                        + bill_df.loc[(each, "subscription_demand_charge"), m]
                        + bill_df.loc[(each, "subscription_fixed_charge"), m]
                    )

                    # Store the total energy purchased under the subscription tariff
                    bill_df.loc[
                        (each, "subscription_energy_purchased"), m
                    ] = meter_df.loc[(each, "kw-hr"), m] #SA

                    # Store the total energy purchased during each time-of-use period
                    for k in tou_params["DSO_" + dso_num][m]["periods"].keys():
                        bill_df.loc[
                            (each, "subscription_" + k + "_energy_purchased"), m
                        ] = sum(
                            bl_demand_df.loc[:, each]
                            .between_time(
                                str(
                                    tou_params["DSO_" + dso_num][m]["periods"][k][
                                        "hour_start"
                                    ][h]
                                )
                                + ":00",
                                str(
                                    tou_params["DSO_" + dso_num][m]["periods"][k][
                                        "hour_end"
                                    ][h]
                                )
                                + ":00"
                                if tou_params["DSO_" + dso_num][m]["periods"][k][
                                    "hour_end"
                                ][h]
                                != 24
                                else "0:00",
                                inclusive="left",
                            )
                            .sum()
                            for h in range(
                                len(
                                    tou_params["DSO_" + dso_num][m]["periods"][k][
                                        "hour_start"
                                    ]
                                )
                            )
                        )

                    # Calculate the average price under the subscription tariff
                    if bl_demand_df.loc[:, each].sum() == 0:
                        bill_df.loc[(each, "subscription_average_price"), m] = 0
                    else:
                        bill_df.loc[(each, "subscription_average_price"), m] = (
                            bill_df.loc[(each, "subscription_total_charge"), m]
                            / bl_demand_df.loc[:, each].sum()
                        )
                #SA: options START -- option tariff bill
                elif rate_scenario == "options":
                    # bill_t = market_t * demand_t
                    #          - max(market_t - strike, 0) * baseline_t
                    season = tou_params["DSO_" + dso_num][m]["season"]
                    strike = float(option_rates[season])
                    d = demand_df.loc[:, each].to_numpy(float)
                    b = bl_demand_df.loc[:, each].to_numpy(float)

                    bill_df.loc[(each, "option_market_charge"), m] = float(
                        (market_price_m * d).sum())
                    bill_df.loc[(each, "option_payoff_credit"), m] = -float(
                        (np.maximum(market_price_m - strike, 0.0) * b).sum())
                    bill_df.loc[(each, "option_fixed_charge"), m] = fixed_charge
                    bill_df.loc[(each, "option_total_charge"), m] = (
                            bill_df.loc[(each, "option_market_charge"), m]
                            + bill_df.loc[(each, "option_payoff_credit"), m]
                            + bill_df.loc[(each, "option_fixed_charge"), m]
                    )
                    bill_df.loc[(each, "option_energy_purchased"), m] = \
                        meter_df.loc[(each, "kw-hr"), m]
                    bill_df.loc[(each, "option_baseline_energy"), m] = float(b.sum())

                    if meter_df.loc[(each, "kw-hr"), m] == 0:
                        bill_df.loc[(each, "option_average_price"), m] = 0
                    else:
                        bill_df.loc[(each, "option_average_price"), m] = (
                                bill_df.loc[(each, "option_total_charge"), m]
                                / meter_df.loc[(each, "kw-hr"), m]
                        )
                #SA: options END
                elif rate_scenario == "transactive":
                    # Calculate the consumer's market-related charges under the 
                    # transactive tariff
                    bill_df.loc[(each, "transactive_DA_energy_charge"), m] = (
                        trans_df.loc[(each, "DA_cost"), m] * trans_retail_scale
                    )
                    if include_RT:
                        bill_df.loc[(each, "transactive_RT_energy_charge"), m] = (
                            trans_df.loc[(each, "RT_cost"), m] * trans_retail_scale
                        )
                    else:
                        bill_df.loc[(each, "transactive_RT_energy_charge"), m] = 0.0

                    # Calculate the consumer's fixed charge under the transactive tariff
                    bill_df.loc[
                        (each, "transactive_fixed_charge"), m
                    ] = trans_fixed_charge  * \
                            tariff["DSO_" + dso_num][metadata["billingmeters"][each]["tariff_class"]]["connection_charge_multiplier"]

                    # Calculate the consumer's volumetric energy charge under the
                    # transactive tariff
                    bill_df.loc[(each, "transactive_volumetric_charge"), m] = (
                        meter_df.loc[(each, "kw-hr"), m] * trans_vol_charge
                    )

                    # Calculate the consumer's total bill under the transactive tariff
                    bill_df.loc[(each, "transactive_total_charge"), m] = (
                        bill_df.loc[(each, "transactive_DA_energy_charge"), m]
                        + bill_df.loc[(each, "transactive_RT_energy_charge"), m]
                        #+ bill_df.loc[(each, "transactive_DA_capacity_charge"), m]
                        #+ bill_df.loc[(each, "transactive_RT_capacity_charge"), m]
                        + bill_df.loc[(each, "transactive_fixed_charge"), m]
                        + bill_df.loc[(each, "transactive_volumetric_charge"), m]
                    )

                    # Store the total energy purchased under the transactive tariff
                    bill_df.loc[
                        (each, "transactive_energy_purchased"), m
                    ] = meter_df.loc[(each, "kw-hr"), m]

                    # Calculate the average price under the transactive rate
                    if meter_df.loc[(each, "kw-hr"), m] == 0:
                        bill_df.loc[(each, "transactive_average_price"), m] = 0
                    else:
                        bill_df.loc[(each, "transactive_average_price"), m] = (
                            bill_df.loc[(each, "transactive_total_charge"), m]
                            / meter_df.loc[(each, "kw-hr"), m]
                        )
                elif rate_scenario == "dsot":
                    # Calculate the consumer's market-related charges under the DSO+T 
                    # tariff
                    bill_df.loc[(each, "dsot_DA_energy_charge"), m] = (
                        trans_df.loc[(each, "DA_cost"), m] * trans_retail_scale
                    )
                    if include_RT:
                        bill_df.loc[(each, "dsot_RT_energy_charge"), m] = (
                            trans_df.loc[(each, "RT_cost"), m] * trans_retail_scale
                        )
                    else:
                        bill_df.loc[(each, "dsot_RT_energy_charge"), m] = 0.0

                    # Calculate the consumer's fixed charge under the DSO+T tariff
                    bill_df.loc[(each, "dsot_fixed_charge"), m] = trans_fixed_charge

                    # Calculate the consumer's volumetric energy charge under the DSO+T
                    # tariff
                    bill_df.loc[(each, "dsot_volumetric_charge"), m] = (
                        meter_df.loc[(each, "kw-hr"), m] * trans_vol_charge
                    )

                    # Calculate the consumer's total bill under the DSO+T tariff
                    bill_df.loc[(each, "dsot_total_charge"), m] = (
                        bill_df.loc[(each, "dsot_DA_energy_charge"), m]
                        + bill_df.loc[(each, "dsot_RT_energy_charge"), m]
                        + bill_df.loc[(each, "dsot_fixed_charge"), m]
                        + bill_df.loc[(each, "dsot_volumetric_charge"), m]
                    )

                    # Store the total energy purchased under the DSO+T tariff
                    bill_df.loc[(each, "dsot_energy_purchased"), m] = meter_df.loc[
                        (each, "kw-hr"), m
                    ]

                    # Calculate the average price under the DSO+T rate
                    if meter_df.loc[(each, "kw-hr"), m] == 0:
                        bill_df.loc[(each, "dsot_average_price"), m] = 0
                    else:
                        bill_df.loc[(each, "dsot_average_price"), m] = (
                            bill_df.loc[(each, "dsot_total_charge"), m]
                            / meter_df.loc[(each, "kw-hr"), m]
                        )
            else:
                # Calculate the consumer's energy charge under the flat rate tariff
                bill_df.loc[(each, "flat_energy_charge"), m] = flat_rate * meter_df.loc[
                    (each, "kw-hr"), m
                ]

                # Calculate the consumer's tier credit (due to the declining block)
                # rate, if the consumer is eligible
                if metadata["billingmeters"][each]["tariff_class"] in [
                    "residential",
                    "commercial",
                    "industrial",
                ]:
                    bill_df.loc[
                        (each, "flat_energy_charge"), m
                    ] += calculate_tier_credit(
                        dso_num,
                        metadata["billingmeters"][each]["tariff_class"],
                        tariff,
                        meter_df.loc[(each, "kw-hr"), m],
                    )

                # Calculate the consumer's demand charge under the flat rate tariff
                bill_df.loc[(each, "flat_demand_charge"), m] = (
                    demand_charge * meter_df.loc[(each, "max_kw"), m]
                )

                # Calculate the consumer's fixed charge under the flat rate tariff
                bill_df.loc[(each, "flat_fixed_charge"), m] = fixed_charge

                # Calculate the consumer's total bill under the flat rate tariff
                bill_df.loc[(each, "flat_total_charge"), m] = (
                    bill_df.loc[(each, "flat_energy_charge"), m]
                    + bill_df.loc[(each, "flat_demand_charge"), m]
                    + bill_df.loc[(each, "flat_fixed_charge"), m]
                )

                # Store the total energy purchased under the flat tariff
                bill_df.loc[(each, "flat_energy_purchased"), m] = meter_df.loc[
                    (each, "kw-hr"), m
                ]

                # Calculate the average price under the flat tariff
                if meter_df.loc[(each, "kw-hr"), m] == 0:
                    bill_df.loc[(each, "flat_average_price"), m] = 0
                else:
                    bill_df.loc[(each, "flat_average_price"), m] = (
                        bill_df.loc[(each, "flat_total_charge"), m]
                        / meter_df.loc[(each, "kw-hr"), m]
                    )

            # Calculate the totals for each consumer class except for industrial
            # consumers, which are calculated separately below
            if metadata["billingmeters"][each]["tariff_class"] in [
                "residential",
                "commercial",
            ]:
                for component in bill_components:
                    if "average_price" not in component:
                        billsum_df.loc[
                            (
                                metadata["billingmeters"][each]["tariff_class"],
                                component,
                            ),
                            m,
                        ] += (
                            bill_df.loc[(each, component), m] * sf
                        )

        # Calculate totals for the industrial loads. As was done in DSO+T, all
        # industrial loads are lumped into one entity that includes the individual-
        # metered industrial loads considered above (generally small and representing
        # street lights) and bulk industrial loads that are large and flat.
        billsum_df.loc[
            ("industrial", "flat_energy_charge"), m
        ] = flat_rate * energy_sum_df.loc[
            ("industrial", "kw-hr"), m
        ] + calculate_tier_credit(
            dso_num,
            "industrial",
            tariff,
            energy_sum_df.loc[("industrial", "kw-hr"), m],
        )
        billsum_df.loc[("industrial", "flat_demand_charge"), m] = (
            tariff["DSO_" + dso_num]["industrial"]["demand_charge"]
            * energy_sum_df.loc[("industrial", "demand_quantity"), m]
        )
        
        #SA: fixed charge is now based on tariff class START
        industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
        billsum_df.loc[("industrial", "flat_fixed_charge"), m] = (
                industrial_fixed_charge * num_ind_cust
        )
        # SA: fixed charge is now based on tariff class END
        billsum_df.loc[("industrial", "flat_total_charge"), m] = (
            billsum_df.loc[("industrial", "flat_energy_charge"), m]
            + billsum_df.loc[("industrial", "flat_demand_charge"), m]
            + billsum_df.loc[("industrial", "flat_fixed_charge"), m]
        )
        billsum_df.loc[("industrial", "flat_energy_purchased"), m] = energy_sum_df.loc[
            ("industrial", "kw-hr"), m
        ]

    # Calculate the totals across all consumer classes
    for component in bill_components:
        if "average_price" not in component:
            for load in ["residential", "commercial", "industrial"]:
                billsum_df.loc[("total", component), :] += billsum_df.loc[
                    (load, component), :
                ]

    # Calculate the annual sums
    bill_df["sum"] = bill_df.loc[
        :, bill_df.columns[~bill_df.columns.str.contains("sum")]
    ].sum(axis=1)
    billsum_df["sum"] = billsum_df.loc[
        :, billsum_df.columns[~billsum_df.columns.str.contains("sum")]
    ].sum(axis=1)

    # Calculate bill volatility
    bill_df["volatility"] = (bill_df.loc[:, months].max(axis=1) - bill_df.loc[:, months].min(axis=1))  \
        / bill_df.loc[:, months].mean(axis=1)

    # Calculate the average prices at the meter level
    for each in metadata["billingmeters"]:
        if bill_df.loc[(each, "flat_energy_purchased"), "sum"] == 0.0:
            bill_df.loc[(each, "flat_average_price"), "sum"] = 0.0
        else:
            bill_df.loc[(each, "flat_average_price"), "sum"] = (
                bill_df.loc[(each, "flat_total_charge"), "sum"]
                / bill_df.loc[(each, "flat_energy_purchased"), "sum"]
            )
        if rate_scenario == "time-of-use":
            if bill_df.loc[(each, "tou_energy_purchased"), "sum"] == 0.0:
                bill_df.loc[(each, "tou_average_price"), "sum"] = 0.0
            else:
                bill_df.loc[(each, "tou_average_price"), "sum"] = (
                    bill_df.loc[(each, "tou_total_charge"), "sum"]
                    / bill_df.loc[(each, "tou_energy_purchased"), "sum"]
                )
        elif rate_scenario == "subscription":
            if bill_df.loc[(each, "subscription_energy_purchased"), "sum"] == 0.0:
                bill_df.loc[(each, "subscription_average_price"), "sum"] = 0.0
            else:
                bill_df.loc[(each, "subscription_average_price"), "sum"] = (
                    bill_df.loc[(each, "subscription_total_charge"), "sum"]
                    / bill_df.loc[(each, "subscription_energy_purchased"), "sum"]
                )
        #SA: options START
        elif rate_scenario == "options":
            if bill_df.loc[(each, "option_energy_purchased"), "sum"] == 0.0:
                bill_df.loc[(each, "option_average_price"), "sum"] = 0.0
            else:
                bill_df.loc[(each, "option_average_price"), "sum"] = (
                        bill_df.loc[(each, "option_total_charge"), "sum"]
                        / bill_df.loc[(each, "option_energy_purchased"), "sum"]
                )
        #SA: options END
        elif rate_scenario == "transactive":
            if bill_df.loc[(each, "transactive_energy_purchased"), "sum"] == 0.0:
                bill_df.loc[(each, "transactive_average_price"), "sum"] = 0.0
            else:
                bill_df.loc[(each, "transactive_average_price"), "sum"] = (
                    bill_df.loc[(each, "transactive_total_charge"), "sum"]
                    / bill_df.loc[(each, "transactive_energy_purchased"), "sum"]
                )
        elif rate_scenario == "dsot":
            if bill_df.loc[(each, "dsot_energy_purchased"), "sum"] == 0.0:
                bill_df.loc[(each, "dsot_average_price"), "sum"] = 0.0
            else:
                bill_df.loc[(each, "dsot_average_price"), "sum"] = (
                    bill_df.loc[(each, "dsot_total_charge"), "sum"]
                    / bill_df.loc[(each, "dsot_energy_purchased"), "sum"]
                )
        
    # Calculate the average prices at the sector level
    for load in ["residential", "commercial", "industrial", "total"]:
        billsum_df.loc[(load, "flat_average_price")] = (
            billsum_df.loc[(load, "flat_total_charge")]
            / billsum_df.loc[(load, "flat_energy_purchased")]
        )
        if rate_scenario == "time-of-use":
            billsum_df.loc[(load, "tou_average_price")] = (
                billsum_df.loc[(load, "tou_total_charge")]
                / billsum_df.loc[(load, "tou_energy_purchased")]
            )
        elif rate_scenario == "subscription":
            billsum_df.loc[(load, "subscription_average_price")] = (
                billsum_df.loc[(load, "subscription_total_charge")]
                / billsum_df.loc[(load, "subscription_energy_purchased")]
            )
        #SA: options START
        elif rate_scenario == "options":
            billsum_df.loc[(load, "option_average_price")] = (
                    billsum_df.loc[(load, "option_total_charge")]
                    / billsum_df.loc[(load, "option_energy_purchased")]
            )
        #SA: options END
        elif rate_scenario == "transactive":
            billsum_df.loc[(load, "transactive_average_price")] = (
                billsum_df.loc[(load, "transactive_total_charge")]
                / billsum_df.loc[(load, "transactive_energy_purchased")]
            )
        elif rate_scenario == "dsot":
            billsum_df.loc[(load, "dsot_average_price")] = (
                billsum_df.loc[(load, "dsot_total_charge")]
                / billsum_df.loc[(load, "dsot_energy_purchased")]
            )

    # Return the bill DataFrames
    return bill_df, billsum_df


def calculate_tier_credit(dso_num, tariff_class, tariff, total_energy):
    """Calculate the tier credit added to the consumers' bills from the declining-block 
    rate.
    Args:
        dso_num (str): A string specifying the number of the DSO being considered.
        tariff_class (str): Indicates the type of consumer that is under consideration.
        tariff (dict): A dictionary of pertinant tariff information. Includes information 
        for the volumetric rates (i.e., flat and time-of-use).
        total_energy (float): Consumer's total energy consumption for the month.
    Returns:
        tier_credit (float): The tier credit that will be applied to the energy portion 
        of the consumer's bill.
    """

    # Specify the parameters of the declining-block tiers of the tiered rate
    tier_info = {
        1: {
            "price": 0,
            "threshold": tariff["DSO_" + dso_num][tariff_class]["tier_1"]["max_quantity"],
        },
        2: {
            "price": tariff["DSO_" + dso_num][tariff_class]["tier_1"]["price"],
            "threshold": tariff["DSO_" + dso_num][tariff_class]["tier_2"]["max_quantity"],
        },
        3: {
            "price": sum(
                tariff["DSO_" + dso_num][tariff_class]["tier_" + str(i)]["price"]
                for i in range(1, 3)
            ),
            "threshold": tariff["DSO_" + dso_num][tariff_class]["tier_3"]["max_quantity"],
        },
    }

    # Calculate the tier credit
    tier_credit = 0
    for b in tier_info:
        if b == 1:
            prev_threshold = 0
        else:
            prev_threshold = tier_info[b - 1]["threshold"]
        tier_credit += tier_info[b]["price"] * max(
            min(
                total_energy - prev_threshold,
                tier_info[b]["threshold"] - prev_threshold,
            ),
            0,
        )

    # Return the tier credit
    return tier_credit


# ============================= #SA: OPTIONS =============================
# SA: options -- multiplier ladder and billing choice.
#   The ladder runs from 1.0 (strike = subscription price) up to
#   OPTION_MULTIPLIER_MAX in OPTION_MULTIPLIER_STEP increments, plus one
#   capping point whose strike is max(market_price) + OPTION_PRICE_HEADROOM.
#
#   OPTION_BILLED_MULTIPLIER selects which single multiplier is used for the
#   customer bills, and therefore Master_Customer_Dataframe.csv. It accepts:
#     a number          e.g. 1.0, 1.2, 1.5 -- billed at that multiplier
#     "baseline"        1.0; strike equals the subscription price
#     "ladder_max"      the top of the stepped ladder, e.g. 1.5
#     "cap"             the capping multiplier (option never in the money)
#     "min_recovering"  smallest ladder point that recovers expenses; falls
#                       back to "ladder_max" with a warning if none does
OPTION_MULTIPLIER_STEP = 0.1
OPTION_MULTIPLIER_MAX = 1.5
OPTION_PRICE_HEADROOM = 0.01
OPTION_BILLED_MULTIPLIER = 1.0

# SA: options -- when True the trajectory and participation figures show only
# the stepped ladder, with the capping point annotated. The cap multiplier is
# typically an order of magnitude above the ladder and otherwise compresses
# every informative point into the far left of the axis.
OPTION_PLOT_LADDER_ONLY = True

# SA: options -- presentation styling, applied via plt.rc_context so it
# cannot leak into figures produced elsewhere in this module.
PPT_STYLE = {
    "font.size": 16,
    "axes.titlesize": 20,
    "axes.labelsize": 18,
    "xtick.labelsize": 15,
    "ytick.labelsize": 15,
    "legend.fontsize": 15,
    "axes.linewidth": 1.4,
    "lines.linewidth": 2.6,
    "lines.markersize": 9,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
}
PPT_COLORS = {
    "expenses": "#D62728",
    "flat": "#2CA02C",
    "nonenergy": "#9467BD",
    "option": "#4C78A8",
    "total": "#FF7F0E",
    "res": "#4C78A8",
    "comm": "#FF7F0E",
}

def load_seasonal_demand_profiles(
        case_path,
        base_case_path,
        dso_num,
        seasons_dict,
        mult_case="time_varying",
        bl_demand_df_multiplier=1.0,
):
    """Load and seasonally concatenate hourly per-meter demand and baseline demand.

    Args:
        case_path (str): Case folder whose parent contains the monthly folders.
        base_case_path (str): Reference case containing the baseline demand.
        dso_num (str): DSO number.
        seasons_dict (dict): season -> list of 3-letter month abbreviations.
        mult_case (str): Baseline demand variant; 'time_varying' uses the
            unsuffixed filename.
        bl_demand_df_multiplier (float): Scales the baseline demand.

    Returns:
        (dict, dict): demand_df and bl_demand_df, each keyed by season.
    """
    month_map = {
        "Jan": "01", "Feb": "02", "Mar": "03", "Apr": "04",
        "May": "05", "Jun": "06", "Jul": "07", "Aug": "08",
        "Sep": "09", "Oct": "10", "Nov": "11", "Dec": "12",
    }
    parent_path = os.path.dirname(case_path)
    bl_name = (
        "Substation_" + dso_num + "_baseline_demand_by_meter.h5"
        if mult_case == "time_varying"
        else "Substation_" + dso_num
             + "_baseline_demand_by_meter_" + mult_case + ".h5"
    )

    demand_df = {}
    bl_demand_df = {}
    for s in seasons_dict:
        bl_frames = []
        frames = []
        for m in seasons_dict[s]:
            folder = [
                p for p in os.listdir(parent_path)
                if len(p) > 10 and p[7:9] == month_map[m]
            ][0]
            bl_frames.append(
                pd.read_hdf(
                    os.path.join(base_case_path, folder,
                                 "Substation_" + dso_num, bl_name),
                    key="demand", mode="r",
                ) * float(bl_demand_df_multiplier)
            )
            frames.append(
                pd.read_hdf(
                    os.path.join(parent_path, folder, "Substation_" + dso_num,
                                 "Substation_" + dso_num + "_demand_by_meter.h5"),
                    key="demand", mode="r",
                )
            )
        bl_demand_df[s] = pd.concat(bl_frames) if len(bl_frames) > 1 else bl_frames[0]
        demand_df[s] = pd.concat(frames) if len(frames) > 1 else frames[0]

    return demand_df, bl_demand_df


def design_option_tariff_from_design(
        out_path,
        dso_num,
        metadata,
        design,
        market_price,
        demand_df,
        bl_demand_df,
        seasons_dict,
        sf,
        industrial_file,          # SA: options -- bulk industrial load source
        tariff,                   # SA: options -- fixed and demand charges
        meter_df,                 # SA: options -- monthly max_kw and kw-hr
        energy_sum_df,            # SA: options -- industrial demand quantity
        months,                   # SA: options -- month labels
        num_ind_cust,             # SA: options -- industrial customer count
        scan_multipliers=None,
        step=OPTION_MULTIPLIER_STEP,
        max_multiplier=OPTION_MULTIPLIER_MAX,
        headroom=OPTION_PRICE_HEADROOM,
        billed_multiplier=OPTION_BILLED_MULTIPLIER,
        save=True,
        save_settlement_detail=True,
):
    """Design an option-based tariff from a saved subscription rate design.

    Participating residential and commercial customers:
        option_price_s = multiplier * subscription_rate_s
        bill_t = market_price_t * demand_t
                 - max(market_price_t - option_price_s, 0) * baseline_demand_t
    All other customers (non-participating residential/commercial, metered
    industrial, and the bulk industrial load) pay flat_rate * demand_t.

    Revenue is reported in three parts. The option and flat energy legs vary
    with the multiplier; the non-energy leg (fixed charges, demand charges,
    and tier credits) does not. The non-energy leg is computed from meter_df
    and energy_sum_df, the same sources calculate_consumer_bills uses, so the
    coverage reported here is comparable with the surplus returned by
    DSO_rate_making.

    The bulk industrial load is read from industrial_file exactly as the
    subscription design reads it: day 1, converted to kW, row 0 taken as a
    constant kW held flat over every hour of the season.

    Figures are written to a plot/ subfolder of out_path; CSVs to out_path.

    Returns:
        (pandas.DataFrame, dict, pandas.DataFrame): the selected design, the
        seasonal option prices, and the multiplier trajectory.
    """
    dso_num = str(dso_num)
    sf = float(sf)
    flat_rate = float(design["flat_rate"])
    subscription_rates = {
        s: float(design["subscription_rate"][s]) for s in seasons_dict
    }
    total_expenses = float(sum(design["dso_expenses"][s] for s in seasons_dict))

    # ---- classify meters ----
    option_meters, flat_rc_meters, flat_industrial_meters = [], [], []
    for meter, info in metadata["billingmeters"].items():
        tc = info["tariff_class"]
        if tc in ("residential", "commercial"):
            (option_meters if info["cust_participating"]
             else flat_rc_meters).append(meter)
        elif tc == "industrial":
            flat_industrial_meters.append(meter)

    # SA: options -- all industrial load is valued at the flat rate here, so a
    # participating industrial meter would be billed the option tariff by
    # calculate_consumer_bills while being valued as flat. Not expected in the
    # current metadata, but assert rather than assume.
    bad = [m for m, i in metadata["billingmeters"].items()
           if i["tariff_class"] == "industrial" and i["cust_participating"]]
    if bad:
        raise ValueError(
            f"{len(bad)} industrial meter(s) flagged cust_participating "
            f"(first: {bad[0]}). The option design values all industrial load "
            "at the flat rate; participating industrial would be billed "
            "inconsistently.")

    # Per-class meter lists reused by the energy and settlement reporting
    class_meters = {
        "residential_participating": [
            m for m in option_meters
            if metadata["billingmeters"][m]["tariff_class"] == "residential"],
        "commercial_participating": [
            m for m in option_meters
            if metadata["billingmeters"][m]["tariff_class"] == "commercial"],
        "residential_nonparticipating": [
            m for m in flat_rc_meters
            if metadata["billingmeters"][m]["tariff_class"] == "residential"],
        "commercial_nonparticipating": [
            m for m in flat_rc_meters
            if metadata["billingmeters"][m]["tariff_class"] == "commercial"],
        "industrial": flat_industrial_meters,
    }

    # ---- bulk industrial load, read exactly as the subscription design ----
    # load_indust_data returns MW; *1000 converts to kW and row 0 of day 1 is
    # taken as a constant kW held flat over every hour. Already at DSO scale,
    # so never multiplied by sf. The bulk entity exists only in this file,
    # not in metadata["billingmeters"].
    indust_df = load_indust_data(industrial_file, range(1, 2)) * 1000
    bulk_industrial_kw = float(indust_df.loc[0, "Bus" + dso_num])

    # Hour count taken from the baseline, exactly as the subscription design
    # does via bl_demand_df[s].shape[0]. The hourly settlement detail is built
    # on the demand index, so the two must be the same length or the aggregate
    # and the detail will not reconcile. A divergence means the baseline and
    # the case cover different periods, which would also break the
    # subscription net-deviation sum, so stop rather than continue.
    for s in seasons_dict:
        if bl_demand_df[s].shape[0] != demand_df[s].shape[0]:
            raise ValueError(
                f"Season {s}: the baseline has {bl_demand_df[s].shape[0]} "
                f"hours but the case demand has {demand_df[s].shape[0]}. The "
                "baseline is read from base_case_path and the demand from the "
                "case folder; they must cover the same months and days.")
    bulk_industrial_energy = {
        s: bulk_industrial_kw * bl_demand_df[s].shape[0] for s in seasons_dict
    }
    bulk_industrial_energy_total = sum(
        bulk_industrial_energy[s] for s in seasons_dict)

    # ---- fixed, demand, and tier revenue; independent of the multiplier ----
    # base_connection_charge has already been resolved from
    # fixed_charge_factor to a scalar by DSO_rate_making, so it is read
    # directly. Charges are $/month, hence the len(months) factor. R/C is
    # scaled by sf; industrial is already at DSO scale.
    n_months = len(months)
    fixed_option_rc = sf * n_months * sum(
        get_base_connection_charge(
            tariff, dso_num, metadata["billingmeters"][m]["tariff_class"])
        for m in option_meters)
    fixed_flat_rc = sf * n_months * sum(
        get_base_connection_charge(
            tariff, dso_num, metadata["billingmeters"][m]["tariff_class"])
        for m in flat_rc_meters)
    fixed_industrial = (
        get_base_connection_charge(tariff, dso_num, "industrial")
        * n_months * num_ind_cust)

    # Non-participating R/C demand charges and tier credits, from meter_df so
    # they match calculate_consumer_bills exactly. Participating customers pay
    # no demand charge under the option tariff.
    demand_flat_rc = 0.0
    tier_flat_rc = 0.0
    for m_name in flat_rc_meters:
        tc = metadata["billingmeters"][m_name]["tariff_class"]
        dc = tariff["DSO_" + dso_num][tc]["demand_charge"]
        demand_flat_rc += dc * sum(
            meter_df.loc[(m_name, "max_kw"), mo] for mo in months)
        tier_flat_rc += sum(
            calculate_tier_credit(
                dso_num, tc, tariff, meter_df.loc[(m_name, "kw-hr"), mo])
            for mo in months)
    demand_flat_rc *= sf
    tier_flat_rc *= sf

    # Industrial demand charge and tier credit, from energy_sum_df, which
    # already carries the bulk load at DSO scale.
    demand_industrial = tariff["DSO_" + dso_num]["industrial"][
        "demand_charge"] * sum(
        energy_sum_df.loc[("industrial", "demand_quantity"), mo]
        for mo in months)
    tier_industrial = sum(
        calculate_tier_credit(
            dso_num, "industrial", tariff,
            energy_sum_df.loc[("industrial", "kw-hr"), mo])
        for mo in months)

    nonenergy_revenue = (
        fixed_option_rc + fixed_flat_rc + fixed_industrial
        + demand_flat_rc + tier_flat_rc
        + demand_industrial + tier_industrial)

    # SA: options START -- explicit multiplier ladder
    market_max = max(float(np.asarray(market_price[s], dtype=float).max())
                     for s in seasons_dict)
    target_price = market_max + float(headroom)
    min_rate = min(subscription_rates[s] for s in seasons_dict)
    cap_multiplier = (target_price / min_rate) if min_rate > 0 else None
    if scan_multipliers is None:
        n_steps = int(round((float(max_multiplier) - 1.0) / float(step))) + 1
        ladder = [round(1.0 + i * float(step), 6) for i in range(n_steps)]
        if cap_multiplier is not None and cap_multiplier > ladder[-1]:
            ladder.append(round(cap_multiplier, 6))
        scan_multipliers = tuple(ladder)
    ladder_only = tuple(
        m for m in scan_multipliers
        if cap_multiplier is None or m < cap_multiplier - 1e-9)

    print(f"\nDSO {dso_num}: option-price ladder")
    print(f"  fixed_charge_factor = {design.get('fixed_charge_factor')}")
    print(f"  step = {step}, max = {max_multiplier}, "
          f"headroom = ${headroom:.2f}/kWh")
    print(f"  market price maximum = ${market_max:.6f}/kWh")
    print(f"  capping strike       = ${target_price:.6f}/kWh")
    for s in seasons_dict:
        print(f"  {s}: subscription price ${subscription_rates[s]:.6f}/kWh")
    print(f"\n  {'Multiplier':>12}{'Strike ($/kWh)':>18}{'Note':>22}")
    print("  " + "-" * 50)
    for m in scan_multipliers:
        note = ""
        if cap_multiplier is not None and abs(m - cap_multiplier) < 1e-9:
            note = "cap: never in money"
        elif abs(m - 1.0) < 1e-9:
            note = "= subscription price"
        strikes = "/".join(f"{m * subscription_rates[s]:.6f}"
                           for s in seasons_dict)
        print(f"  {m:>12.4f}{strikes:>18}{note:>22}")
    print()
    print(f"DSO {dso_num}: non-energy revenue ${nonenergy_revenue:,.2f}")
    print(f"  option fixed      ${fixed_option_rc:,.0f}")
    print(f"  flat R/C fixed    ${fixed_flat_rc:,.0f}")
    print(f"  industrial fixed  ${fixed_industrial:,.0f}")
    print(f"  flat R/C demand   ${demand_flat_rc:,.0f}")
    print(f"  industrial demand ${demand_industrial:,.0f}")
    print(f"  tier credits      ${tier_flat_rc + tier_industrial:,.0f}")
    print(f"  bulk industrial   {bulk_industrial_kw:,.1f} kW, "
          f"{bulk_industrial_energy_total:,.0f} kWh/yr")
    print()
    # SA: options END

    # ---- precompute per-season arrays ----
    price, option_demand, option_volume = {}, {}, {}
    flat_rc_energy = 0.0
    flat_industrial_metered_energy = 0.0
    for s in seasons_dict:
        index = demand_df[s].index
        price[s] = np.asarray(market_price[s], dtype=float)[:, None]
        option_demand[s] = demand_df[s].loc[index, option_meters].to_numpy(float)
        option_volume[s] = bl_demand_df[s].loc[index, option_meters].to_numpy(float)
        flat_rc_energy += float(
            demand_df[s].loc[index, flat_rc_meters].to_numpy(float).sum())
        flat_industrial_metered_energy += float(
            demand_df[s].loc[index, flat_industrial_meters].to_numpy(float).sum())

    # SA: options -- metered (street-light scale) plus bulk industrial
    flat_industrial_energy = (
        flat_industrial_metered_energy + bulk_industrial_energy_total)

    # ---- flat-rate energy revenue does not depend on the multiplier ----
    flat_revenue = (
            sf * flat_rate * flat_rc_energy + flat_rate * flat_industrial_energy
    )

    def option_revenue(multiplier):
        revenue = 0.0
        for s in seasons_dict:
            option_price = float(multiplier) * subscription_rates[s]
            payoff = np.maximum(price[s] - option_price, 0.0)
            revenue += float(
                (price[s] * option_demand[s] - payoff * option_volume[s]).sum())
        return sf * revenue

    # ---- per-class annual energy at DSO scale; fixed across multipliers ----
    energy_by_class = {}
    for label in ("residential", "commercial"):
        all_cols = [m for m in metadata["billingmeters"]
                    if metadata["billingmeters"][m]["tariff_class"] == label]
        energy_by_class[label] = sf * sum(
            float(demand_df[s]
                  .loc[:, [c for c in all_cols if c in demand_df[s].columns]]
                  .to_numpy(float).sum())
            for s in seasons_dict)
    for label in ("residential_participating", "commercial_participating"):
        energy_by_class[label] = sf * sum(
            float(demand_df[s]
                  .loc[:, [c for c in class_meters[label]
                           if c in demand_df[s].columns]]
                  .to_numpy(float).sum())
            for s in seasons_dict)
    energy_by_class["industrial"] = sum(
        float(demand_df[s]
              .loc[:, [c for c in class_meters["industrial"]
                       if c in demand_df[s].columns]]
              .to_numpy(float).sum())
        for s in seasons_dict) + bulk_industrial_energy_total

    def settlement_detail(multiplier):
        """Hourly settlement detail. For each hour and customer class, reports
        how much energy settles at the option strike, at the market price, or
        at the flat rate, together with the resulting revenue.

        All energy and revenue columns are at DSO scale: residential and
        commercial quantities are multiplied by sf, while industrial
        quantities are already at DSO scale. This keeps revenue / energy
        interpretable as a $/kWh price on every row.

        Note that energy_at_market_price_kwh is signed: it is negative in
        in-the-money hours where demand falls below baseline, which reflects
        the customer being paid for consuming less than their baseline.

        This is an energy-only view. Fixed charges, demand charges, and tier
        credits are held in nonenergy_revenue and are not represented here.

        SA: options -- the bulk industrial load is emitted as its own
        'industrial_bulk' class. It is not a GLM billing meter, so it would
        otherwise be missing and the hourly sum would not reconcile.
        """
        frames = []
        for s in seasons_dict:
            option_price = float(multiplier) * subscription_rates[s]
            mp = np.asarray(market_price[s], dtype=float)
            itm = mp > option_price
            times = [str(t) for t in demand_df[s].index]
            n = len(times)

            # Participating residential and commercial: option settlement
            for label in ("residential_participating",
                          "commercial_participating"):
                cols = [c for c in class_meters[label]
                        if c in demand_df[s].columns]
                if not cols:
                    continue
                d = demand_df[s].loc[:, cols].to_numpy(float).sum(axis=1) * sf
                b = bl_demand_df[s].loc[:, cols].to_numpy(float).sum(axis=1) * sf
                e_option = np.where(itm, b, 0.0)
                frames.append(pd.DataFrame({
                    "time": times,
                    "season": s,
                    "customer_class": label,
                    "settlement_basis": "option",
                    "market_price": mp,
                    "option_price": option_price,
                    "in_the_money": itm,
                    "demand_kwh": d,
                    "baseline_kwh": b,
                    "energy_at_option_price_kwh": e_option,
                    "energy_at_market_price_kwh": d - e_option,
                    "energy_at_flat_rate_kwh": np.zeros(n),
                    "revenue": (mp * d
                                - np.maximum(mp - option_price, 0.0) * b),
                }))

            # Everyone else: flat-rate settlement
            for label, scale in [
                ("residential_nonparticipating", sf),
                ("commercial_nonparticipating", sf),
                ("industrial", 1.0),
            ]:
                cols = [c for c in class_meters[label]
                        if c in demand_df[s].columns]
                if not cols:
                    continue
                d = demand_df[s].loc[:, cols].to_numpy(float).sum(axis=1) * scale
                frames.append(pd.DataFrame({
                    "time": times,
                    "season": s,
                    "customer_class": label,
                    "settlement_basis": "flat",
                    "market_price": mp,
                    "option_price": np.nan,
                    "in_the_money": False,
                    "demand_kwh": d,
                    "baseline_kwh": np.nan,
                    "energy_at_option_price_kwh": np.zeros(n),
                    "energy_at_market_price_kwh": np.zeros(n),
                    "energy_at_flat_rate_kwh": d,
                    "revenue": flat_rate * d,
                }))

            # SA: options START -- bulk industrial load, flat-rate settlement.
            # Not a GLM billing meter, so it must be emitted explicitly.
            # Constant kW in every hour; already at DSO scale (no sf).
            if bulk_industrial_kw != 0.0:
                d = np.full(n, bulk_industrial_kw)
                frames.append(pd.DataFrame({
                    "time": times,
                    "season": s,
                    "customer_class": "industrial_bulk",
                    "settlement_basis": "flat",
                    "market_price": mp,
                    "option_price": np.nan,
                    "in_the_money": False,
                    "demand_kwh": d,
                    "baseline_kwh": np.nan,
                    "energy_at_option_price_kwh": np.zeros(n),
                    "energy_at_market_price_kwh": np.zeros(n),
                    "energy_at_flat_rate_kwh": d,
                    "revenue": flat_rate * d,
                }))
            # SA: options END

        return (pd.concat(frames, ignore_index=True)
                .sort_values(["time", "customer_class"])
                .reset_index(drop=True))

    # ---- evaluate the specified multipliers ----
    trajectory = []
    participation = []
    for candidate in scan_multipliers:
        opt_rev = option_revenue(candidate)
        total_rev = opt_rev + flat_revenue + nonenergy_revenue
        detail = settlement_detail(candidate)

        # The hourly detail is energy-only, so the non-energy leg is added
        # back before comparing with the aggregate.
        recon = float(detail["revenue"].sum()) + nonenergy_revenue
        if abs(recon - total_rev) > max(1.0, 1e-9 * abs(total_rev)):
            print(f"  WARNING multiplier {candidate:.2f}: hourly detail "
                  f"${recon:,.2f} does not match aggregate ${total_rev:,.2f}")
        if save and save_settlement_detail:
            detail.to_csv(
                os.path.join(
                    out_path,
                    f"DSO_{dso_num}_option_settlement_mult{candidate:.2f}.csv"),
                index=False,
            )
        opt_capped = float(detail["energy_at_option_price_kwh"].sum())
        opt_market = float(detail["energy_at_market_price_kwh"].sum())

        # ---- settlement participation stats by customer class ----
        rev_option = np.where(detail["in_the_money"],
                              detail["option_price"].fillna(0.0)
                              * detail["energy_at_option_price_kwh"],
                              0.0)
        detail_rev_market = detail["revenue"].to_numpy(float) - rev_option
        rc_classes = ["residential_participating", "commercial_participating",
                      "residential_nonparticipating",
                      "commercial_nonparticipating"]
        part_classes = ["residential_participating",
                        "commercial_participating"]
        is_rc = detail["customer_class"].isin(rc_classes)
        rc_rev = float(detail.loc[is_rc, "revenue"].sum())
        rc_energy = float(detail.loc[is_rc, "demand_kwh"].sum())
        is_part = detail["customer_class"].isin(part_classes)
        part_rev = float(detail.loc[is_part, "revenue"].sum())
        part_energy = float(detail.loc[is_part, "demand_kwh"].sum())

        for cls in ("residential_participating", "commercial_participating"):
            sel = (detail["customer_class"] == cls).to_numpy()
            if not sel.any():
                continue
            c = detail.loc[sel]
            n_tot = int(sel.sum())
            n_itm = int(c["in_the_money"].sum())
            e_tot = float(c["demand_kwh"].sum())
            e_opt = float(c["energy_at_option_price_kwh"].sum())
            r_tot = float(c["revenue"].sum())
            r_opt = float(rev_option[sel].sum())
            participation.append({
                "multiplier": float(candidate),
                "customer_class": cls,
                "option_price": float(c["option_price"].iloc[0]),
                "hours_total": n_tot,
                "hours_at_option_price": n_itm,
                "pct_hours_at_option_price": 100.0 * n_itm / n_tot,
                "demand_kwh": e_tot,
                "energy_at_option_price_kwh": e_opt,
                "energy_at_market_price_kwh":
                    float(c["energy_at_market_price_kwh"].sum()),
                "pct_energy_at_option_price":
                    100.0 * e_opt / e_tot if e_tot else 0.0,
                "revenue_total": r_tot,
                "revenue_at_option_price": r_opt,
                "revenue_at_market_price": float(detail_rev_market[sel].sum()),
                "pct_revenue_at_option_price":
                    100.0 * r_opt / r_tot if r_tot else 0.0,
                "pct_of_rc_revenue": 100.0 * r_tot / rc_rev if rc_rev else 0.0,
                "pct_of_rc_energy":
                    100.0 * e_tot / rc_energy if rc_energy else 0.0,
                "pct_of_participating_rc_revenue":
                    100.0 * r_tot / part_rev if part_rev else 0.0,
                "pct_of_participating_rc_energy":
                    100.0 * e_tot / part_energy if part_energy else 0.0,
                "participating_rc_revenue_total": part_rev,
                "participating_rc_energy_total": part_energy,
                "rc_revenue_total": rc_rev,
                "rc_energy_total": rc_energy,
                "avg_price_at_option_price":
                    r_opt / e_opt if e_opt else np.nan,
                "avg_price_overall": r_tot / e_tot if e_tot else np.nan,
            })

        row = {
            "multiplier": float(candidate),
            "fixed_charge_factor": design.get("fixed_charge_factor"),
            "option_revenue_M": opt_rev / 1e6,
            "flat_revenue_M": flat_revenue / 1e6,
            "nonenergy_revenue_M": nonenergy_revenue / 1e6,
            "total_revenue_M": total_rev / 1e6,
            "dso_expenses_M": total_expenses / 1e6,
            "expense_coverage_percent": 100.0 * total_rev / total_expenses,
            "residential_energy_kwh": energy_by_class["residential"],
            "residential_participating_energy_kwh":
                energy_by_class["residential_participating"],
            "commercial_energy_kwh": energy_by_class["commercial"],
            "commercial_participating_energy_kwh":
                energy_by_class["commercial_participating"],
            "industrial_energy_kwh": energy_by_class["industrial"],
            "industrial_metered_energy_kwh": flat_industrial_metered_energy,
            "industrial_bulk_energy_kwh": bulk_industrial_energy_total,
            "bulk_industrial_kw": bulk_industrial_kw,
            "energy_settled_at_option_price_kwh": opt_capped,
            "energy_settled_at_market_price_kwh": opt_market,
            "option_capped_share_percent": (
                100.0 * opt_capped / (opt_capped + opt_market)
                if (opt_capped + opt_market) else 0.0),
        }
        for s in seasons_dict:
            mp = np.asarray(market_price[s], dtype=float)
            row[f"{s}_option_price"] = float(candidate) * subscription_rates[s]
            row[f"{s}_hours_in_the_money_percent"] = 100.0 * float(
                (mp > float(candidate) * subscription_rates[s]).mean())
        trajectory.append(row)

    trajectory_df = pd.DataFrame(trajectory)
    participation_df = (pd.DataFrame(participation)
                        .sort_values(["customer_class", "multiplier"])
                        .reset_index(drop=True))

    print("\n" + "=" * 100)
    print(f"DSO {dso_num}: OPTION SETTLEMENT BY CUSTOMER CLASS")
    print("=" * 100)
    for cls in ("residential_participating", "commercial_participating"):
        s = participation_df[participation_df["customer_class"] == cls]
        if s.empty:
            continue
        print(f"\n--- {cls} ---")
        print(f"{'Mult':>8}{'Strike':>10}{'Hrs@opt':>10}{'%Hrs':>8}"
              f"{'%Energy':>10}{'%Revenue':>11}{'Rev($M)':>12}{'%PartRC':>10}")
        print("-" * 90)
        for _, r in s.iterrows():
            print(f"{r['multiplier']:>8.2f}{r['option_price']:>10.5f}"
                  f"{int(r['hours_at_option_price']):>10d}"
                  f"{r['pct_hours_at_option_price']:>8.1f}"
                  f"{r['pct_energy_at_option_price']:>10.1f}"
                  f"{r['pct_revenue_at_option_price']:>11.1f}"
                  f"{r['revenue_total'] / 1e6:>12,.1f}"
                  f"{r['pct_of_participating_rc_revenue']:>10.1f}")
    print("=" * 100 + "\n")

    print("\n" + "=" * 100)
    print(f"DSO {dso_num}: REVENUE VERSUS OPTION MULTIPLIER (MILLIONS OF DOLLARS)")
    print("=" * 100)
    print(f"{'Multiplier':<12}{'Option':>14}{'Flat':>14}{'NonEnergy':>14}"
          f"{'Total':>14}{'Expenses':>14}{'Coverage':>14}")
    print("-" * 100)
    for _, r in trajectory_df.iterrows():
        print(f"{r['multiplier']:<12.2f}{r['option_revenue_M']:>14,.1f}"
              f"{r['flat_revenue_M']:>14,.1f}"
              f"{r['nonenergy_revenue_M']:>14,.1f}"
              f"{r['total_revenue_M']:>14,.1f}"
              f"{r['dso_expenses_M']:>14,.1f}"
              f"{r['expense_coverage_percent']:>13.2f}%")
    print("=" * 100 + "\n")

    # ---- select the multiplier to bill, with no search ----
    def coverage_at(m):
        row = trajectory_df[
            np.isclose(trajectory_df["multiplier"], m, atol=1e-9)]
        return (float(row["expense_coverage_percent"].iloc[0])
                if not row.empty else np.nan)

    rule = str(billed_multiplier).strip().lower() \
        if isinstance(billed_multiplier, str) else None
    if rule is None:
        multiplier = float(billed_multiplier)
        selection_rule = f"explicit ({multiplier:.4f})"
        if not any(np.isclose(multiplier, m, atol=1e-9)
                   for m in scan_multipliers):
            print(f"DSO {dso_num}: billing at multiplier {multiplier:.4f}, "
                  "which is not on the scanned ladder. Its revenue is "
                  "computed directly.")
    elif rule == "baseline":
        multiplier = 1.0
        selection_rule = "baseline (strike = subscription price)"
    elif rule == "ladder_max":
        multiplier = float(max(ladder_only))
        selection_rule = f"ladder_max ({multiplier:.4f})"
    elif rule == "cap":
        if cap_multiplier is None:
            raise ValueError("No capping multiplier is available.")
        multiplier = float(cap_multiplier)
        selection_rule = f"cap ({multiplier:.4f})"
        print(f"DSO {dso_num}: billing at the capping multiplier. The option "
              "is out of the money in every hour, so the baseline volume "
              "does not affect any bill.")
    elif rule == "min_recovering":
        recovering = [m for m in ladder_only if coverage_at(m) >= 100.0]
        if recovering:
            multiplier = float(min(recovering))
            selection_rule = f"min_recovering ({multiplier:.4f})"
        else:
            multiplier = float(max(ladder_only))
            best = np.nanmax(trajectory_df["expense_coverage_percent"])
            selection_rule = f"min_recovering -> ladder_max ({multiplier:.4f})"
            print(f"DSO {dso_num}: no ladder multiplier recovers expenses "
                  f"(best coverage {best:.2f}%). Billing at the top of the "
                  f"ladder, {multiplier:.4f}.")
    else:
        raise ValueError(
            f"billed_multiplier must be a number, 'baseline', 'ladder_max', "
            f"'cap', or 'min_recovering'; got {billed_multiplier!r}")

    selected_option_revenue = option_revenue(multiplier)
    total_revenue = (
        selected_option_revenue + flat_revenue + nonenergy_revenue)
    option_prices = {s: multiplier * subscription_rates[s] for s in seasons_dict}

    for s in seasons_dict:
        season_max = float(np.asarray(market_price[s], dtype=float).max())
        if option_prices[s] >= season_max:
            print(f"DSO {dso_num}, {s}: the strike "
                  f"${option_prices[s]:.6f}/kWh is at or above the seasonal "
                  f"market maximum ${season_max:.6f}/kWh, so the option "
                  "never pays out and the baseline volume is irrelevant.")

    # ---- collect and report the selected design ----
    results = {
        "option_multiplier": multiplier,
        "cap_multiplier": cap_multiplier,
        "market_price_max": market_max,
        "target_strike": target_price,
        "flat_rate": flat_rate,
        "fixed_charge_factor": design.get("fixed_charge_factor"),
        "option_revenue": selected_option_revenue,
        "flat_revenue": flat_revenue,
        "nonenergy_revenue": nonenergy_revenue,
        "fixed_option_rc": fixed_option_rc,
        "fixed_flat_rc": fixed_flat_rc,
        "fixed_industrial": fixed_industrial,
        "demand_flat_rc": demand_flat_rc,
        "demand_industrial": demand_industrial,
        "tier_credit_total": tier_flat_rc + tier_industrial,
        "flat_rc_energy": flat_rc_energy,
        "flat_industrial_energy": flat_industrial_energy,
        "industrial_metered_energy_kwh": flat_industrial_metered_energy,
        "industrial_bulk_energy_kwh": bulk_industrial_energy_total,
        "bulk_industrial_kw": bulk_industrial_kw,
        "total_revenue": total_revenue,
        "dso_expenses": total_expenses,
        "revenue_difference": total_revenue - total_expenses,
        "expense_coverage_percent": 100.0 * total_revenue / total_expenses,
        "option_meter_count": len(option_meters),
        "flat_rc_meter_count": len(flat_rc_meters),
        "flat_industrial_meter_count": len(flat_industrial_meters),
        "residential_energy_kwh": energy_by_class["residential"],
        "residential_participating_energy_kwh":
            energy_by_class["residential_participating"],
        "commercial_energy_kwh": energy_by_class["commercial"],
        "commercial_participating_energy_kwh":
            energy_by_class["commercial_participating"],
        "industrial_energy_kwh": energy_by_class["industrial"],
        "billed_multiplier_rule": selection_rule,
        "billed_multiplier_setting": str(billed_multiplier),
    }
    for s in seasons_dict:
        results[f"{s}_base_option_price"] = subscription_rates[s]
        results[f"{s}_option_price"] = option_prices[s]

    print("\n" + "=" * 72)
    print(f"DSO {dso_num}: OPTION TARIFF DESIGN")
    print("=" * 72)
    print(f"Option multiplier:  {multiplier:.6f}")
    for s in seasons_dict:
        print(f"  {s}: base ${subscription_rates[s]:.6f}/kWh"
              f" -> option ${option_prices[s]:.6f}/kWh")
    print(f"Flat rate:          ${flat_rate:.6f}/kWh")
    print(f"Option revenue:     ${selected_option_revenue:,.2f}")
    print(f"Flat revenue:       ${flat_revenue:,.2f}")
    print(f"Non-energy revenue: ${nonenergy_revenue:,.2f}")
    print(f"Total revenue:      ${total_revenue:,.2f}")
    print(f"DSO expenses:       ${total_expenses:,.2f}")
    print(f"Revenue difference: ${results['revenue_difference']:,.2f}")
    print(f"Expense coverage:   {results['expense_coverage_percent']:.4f}%")
    print("=" * 72 + "\n")

    results_df = pd.DataFrame([results])

    if save:
        # SA: options -- figures go in a plot/ subfolder; CSVs in out_path
        plot_path = os.path.join(out_path, "plot")
        os.makedirs(plot_path, exist_ok=True)

        trajectory_df.to_csv(
            os.path.join(out_path,
                         f"DSO_{dso_num}_option_multiplier_trajectory.csv"),
            index=False)
        results_df.to_csv(
            os.path.join(out_path, f"DSO_{dso_num}_option_tariff_design.csv"),
            index=False)
        participation_df.to_csv(
            os.path.join(out_path, f"DSO_{dso_num}_option_participation.csv"),
            index=False)

        #Restrict the x-axis to the stepped ladder. The cap multiplier is
        # typically an order of magnitude higher and otherwise compresses
        # every informative point into the far left.
        if OPTION_PLOT_LADDER_ONLY and ladder_only:
            hi = max(ladder_only) + 1e-9
            traj_plot = trajectory_df[trajectory_df["multiplier"] <= hi]
            part_plot = participation_df[participation_df["multiplier"] <= hi]
        else:
            traj_plot, part_plot = trajectory_df, participation_df

        with plt.rc_context(PPT_STYLE):
            # ---- figure 1: revenue versus multiplier ----
            fig, ax = plt.subplots(figsize=(14, 8))
            for col, key, marker, label in [
                ("dso_expenses_M", "expenses", "o", "DSO expenses"),
                ("flat_revenue_M", "flat", "s", "Flat energy revenue"),
                ("nonenergy_revenue_M", "nonenergy", "v",
                 "Fixed + demand revenue"),
                ("option_revenue_M", "option", "^", "Option energy revenue"),
                ("total_revenue_M", "total", "D", "Total revenue"),
            ]:
                ax.plot(traj_plot["multiplier"], traj_plot[col],
                        color=PPT_COLORS[key], marker=marker,
                        linestyle="--" if col == "dso_expenses_M" else "-",
                        label=label)
            ax.set_xlabel("Option-price multiplier")
            ax.set_ylabel("Annual amount ($M)")
            ax.set_title(f"DSO {dso_num}: revenue versus option multiplier",
                         pad=42)
            ax.legend(ncol=3, loc="lower center", bbox_to_anchor=(0.5, 1.005),
                      frameon=False)
            
            fig.tight_layout()
            fig.savefig(os.path.join(
                plot_path,
                f"DSO_{dso_num}_option_multiplier_trajectory.png"),
                dpi=200, bbox_inches="tight")
            plt.close(fig)

            # ---- figure 2: settlement participation ----
            fig, axes = plt.subplots(2, 2, figsize=(18, 11))
            style = {"residential_participating": (PPT_COLORS["res"], "o"),
                     "commercial_participating": (PPT_COLORS["comm"], "s")}
            for ax, col, title, ylab in [
                (axes[0, 0], "pct_hours_at_option_price",
                 "Hours settled at the option price", "% of hours"),
                (axes[0, 1], "pct_energy_at_option_price",
                 "Energy settled at the option price", "% of class energy"),
                (axes[1, 0], "pct_revenue_at_option_price",
                 "Revenue collected at the option price",
                 "% of class revenue"),
                (axes[1, 1], "pct_of_participating_rc_revenue",
                 "Class share of participating R/C revenue",
                 "% of participating R/C revenue"),
            ]:
                for cls, (color, marker) in style.items():
                    s = part_plot[part_plot["customer_class"] == cls]
                    if s.empty:
                        continue
                    ax.plot(s["multiplier"], s[col], color=color,
                            marker=marker,
                            label=cls.replace("_", " ").title())
                ax.set_xlabel("Option-price multiplier")
                ax.set_ylabel(ylab)
                ax.set_title(title)
                ax.legend(framealpha=0.9)
            fig.tight_layout()
            fig.savefig(os.path.join(
                plot_path, f"DSO_{dso_num}_option_participation.png"),
                dpi=200, bbox_inches="tight")
            plt.close(fig)

        # ---- annual diagnostics ----
        annual_rows = []
        for s in seasons_dict:
            mp = np.asarray(market_price[s], dtype=float)
            annual_rows.append(pd.DataFrame({
                "time": pd.to_datetime(demand_df[s].index),
                "season": s,
                "market_price": mp,
                "subscription_rate": subscription_rates[s],
                "option_price": option_prices[s],
                "option_payoff": np.maximum(mp - option_prices[s], 0.0),
                "option_load": option_demand[s].sum(axis=1),
            }))
        annual_df = (pd.concat(annual_rows, ignore_index=True)
                     .sort_values("time").reset_index(drop=True))
        annual_df.to_csv(
            os.path.join(out_path, f"DSO_{dso_num}_option_diagnostics.csv"),
            index=False)

        # Reindex onto a continuous hourly axis so any missing hours break the
        # line rather than being bridged by a straight segment
        plot_df = annual_df.set_index("time").reindex(
            pd.date_range(annual_df["time"].min(),
                          annual_df["time"].max(), freq="h"))

        for s in seasons_dict:
            sub = annual_df[annual_df["season"] == s]
            share = 100.0 * float((sub["market_price"]
                                   > sub["option_price"]).mean())
            print(f"DSO {dso_num}, {s}: market price exceeds the option price "
                  f"in {share:.1f}% of hours "
                  f"(option ${option_prices[s]:.6f}/kWh)")

        with plt.rc_context(PPT_STYLE):
            # ---- figure 3: market price versus strike ----
            fig, ax = plt.subplots(figsize=(16, 8))
            ax.plot(plot_df.index, plot_df["market_price"],
                    linewidth=0.9, color=PPT_COLORS["option"], alpha=0.85,
                    label="Market price")
            ax.plot(plot_df.index, plot_df["option_price"],
                    color=PPT_COLORS["expenses"], drawstyle="steps-post",
                    label="Option strike (seasonal)")
            ax.plot(plot_df.index, plot_df["subscription_rate"],
                    color=PPT_COLORS["flat"], linestyle="--",
                    drawstyle="steps-post",
                    label="Subscription rate (seasonal)")
            cols = ["market_price", "option_price", "subscription_rate"]
            vals = plot_df[cols].to_numpy(dtype=float)
            y_hi = float(np.nanpercentile(vals, 99.5))
            y_lo = float(np.nanmin(vals))
            pad = 0.06 * max(y_hi - y_lo, 1e-9)
            # Do not anchor at zero: the price band is narrow and far from
            # zero, so a zero floor wastes most of the axis.
            ax.set_ylim(y_lo - pad, y_hi + pad)
            true_max = float(np.nanmax(vals))
            if true_max > y_hi:
                # Escape the dollar signs or matplotlib parses them as
                # mathtext delimiters and swallows them.
                ax.text(0.99, 0.95,
                        f"axis cropped at \\${y_hi:.3f}/kWh; "
                        f"peak \\${true_max:.3f}/kWh",
                        transform=ax.transAxes, ha="right", va="top",
                        fontsize=14,
                        bbox=dict(boxstyle="round,pad=0.4",
                                  facecolor="#FFF8DC", edgecolor="gray"))
            ax.set_xlabel("Time")
            ax.set_ylabel("Price ($/kWh)")
            ax.set_title(f"DSO {dso_num}: market price versus option strike "
                         f"(multiplier {multiplier:.2f})")
            ax.legend(ncol=3, loc="upper left", framealpha=0.9)
            fig.tight_layout()
            fig.savefig(os.path.join(
                plot_path, f"DSO_{dso_num}_option_price_vs_market.png"),
                dpi=200, bbox_inches="tight")
            plt.close(fig)

        print(f"Option design CSVs written to:\n{out_path}")
        print(f"Option design figures written to:\n{plot_path}\n")

    return results_df, option_prices, trajectory_df
# =========================== #SA: END OPTIONS ===========================

def calculate_tariff_prices(
    case_path,
    base_case_path,
    metadata,
    meter_df,
    trans_df,
    energy_sum_df,
    tariff,
    dso_num,
    sf,
    num_ind_cust,
    industrial_file,
    rate_scenario,
    trans_cost_balance_method=None,
    include_RT=True,
    bl_demand_df_multiplier=1.0, #SA
    mult_case='time_varying',  #SA,
    fixed_charge_factor=0,  #SA: options -- recorded in the design artifact
):
    """Determines the prices that ensure enough revenue is collected to recover the 
    DSO's expenses.
    Args:
        case_path (str): A string specifying the directory path of the case being analyzed.
        base_case_path (str): A string specifying the directory path of the base_case being used as a reference.
        metadata (dict): A dictionary containing the metadata structure of the DSO.
        meter_df (pandas.DataFrame): DataFrame containing consumers' consumption information.
        trans_df (pandas.DataFrame): DataFrame containing consumers' transactive consumption
        information.
        energy_sum_df (pandas.DataFrame): DataFrame containing consumption information for 
        each consumer class.
        tariff (dict): A dictionary of pertinant tariff information. Includes information 
        for the volumetric rates (i.e., flat and time-of-use).
        dso_num (str): A string specifying the number of the DSO being considered.
        sf (float): Scaling factor to scale the GridLAB-D results to TSO scale.
        num_ind_cust (int): Number of industrial consumers.
        industrial_file (str): File path to the bulk industrial loads.
        rate_scenario (str): A str specifying the rate scenario under investigation: flat,
        time-of-use, subscription, transactive, or dsot.
        trans_cost_balance_method (str): A str indicating the cost component of the 
        transactive rate that will be adjusted to recover all unmet costs.
    Returns:
        prices (dict): A dictionary containing the prices that need to be calculated for 
        each of the rates considered in the rate scenario.
    """

    # Determine the months under consideration
    months = list(meter_df.columns[~meter_df.columns.str.contains("sum")])
    # TODO: Remove column renaming once consistent month names are implemented earlier in rate-making code.
    monthsdict = {}

    for i in range(len(months)):
        monthsdict[months[i]] = months[i][:3]
        months[i] = months[i][:3]

    meter_df.rename(columns=monthsdict, inplace=True)
    energy_sum_df.rename(columns=monthsdict, inplace=True)
    trans_df.rename(columns=monthsdict, inplace=True)

    # Specify price components that do not vary in time or by consumer type
    #fixed_charge = tariff["DSO_" + dso_num]["base_connection_charge"] #SA: fixed charge is now based on tariff class
    trans_retail_scale = tariff["DSO_" + dso_num]["transactive_LMP_multiplier"]

    # Initialize the prices dictionary
    prices = {}

    #Only the subscription and options branches assign this
    trans_volumetric_rate_for_sub = None

    # Determine the prices that ensure enough revenue is collected to recover the DSO's
    # expenses for each rate considered in the respective Rate Scenario
    if rate_scenario == "flat":
        # Obtain the DSO expenses (e.g., operational expenditures, capital expenditures)
        dso_expenses = get_total_dso_costs(case_path, dso_num, rate_scenario)

        # Initialize some of the closed-form solution components
        total_consumption_rc = 0
        rev_demand_charge_rc = 0
        rev_fixed_charge_rc = 0
        total_tier_credit_rc = 0

        # Iterate through each consumer to find certain components
        for each in metadata["billingmeters"]:
            #SA: fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
            #SA: fixed charge is now based on tariff class END
            # Calculate the necessary rate components for residential and commercial
            # consumers
            if metadata["billingmeters"][each]["tariff_class"] in [
                "residential",
                "commercial",
            ]:
                # Update total consumption
                total_consumption_rc += meter_df.loc[(each, "kw-hr"), "sum"]

                # Specify the demand charge based on the consumer's sector type
                demand_charge = tariff["DSO_" + dso_num][
                    metadata["billingmeters"][each]["tariff_class"]
                ]["demand_charge"]

                # Update total revenue from demand charges
                rev_demand_charge_rc += demand_charge * sum(
                    meter_df.loc[(each, "max_kw"), m] for m in months
                )

                # Update total revenue from fixed charges
                rev_fixed_charge_rc += fixed_charge * len(months)

                # Update the total tier credit, if the consumer qualifies
                if metadata["billingmeters"][each]["tariff_class"] in [
                    "residential",
                    "commercial",
                ]:
                    total_tier_credit_rc += sum(
                        calculate_tier_credit(
                            dso_num,
                            metadata["billingmeters"][each]["tariff_class"],
                            tariff,
                            meter_df.loc[(each, "kw-hr"), m],
                        )
                        for m in months
                    )

        # Calculate the necessary rate components for industrial consumers
        total_consumption_i = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]
        rev_demand_charge_i = tariff["DSO_" + dso_num]["industrial"][
            "demand_charge"
        ] * sum(energy_sum_df.loc[("industrial", "demand_quantity"), m] for m in months)

        #SA: fixed charge is now based on tariff class START
        fixed_charge_i = get_base_connection_charge(tariff, dso_num, "industrial")
        rev_fixed_charge_i = fixed_charge_i * len(months) * num_ind_cust
        #SA: fixed charge is now based on tariff class END

        total_tier_credit_i = sum(
            calculate_tier_credit(
                dso_num,
                "industrial",
                tariff,
                energy_sum_df.loc[("industrial", "kw-hr"), m],
            )
            for m in months
        )
        
        # Find the energy price for the flat rate
        prices["flat_rate"] = (
            dso_expenses
            - sf * (rev_demand_charge_rc + rev_fixed_charge_rc + total_tier_credit_rc)
            - rev_demand_charge_i
            - rev_fixed_charge_i
            - total_tier_credit_i
        ) / (sf * total_consumption_rc + total_consumption_i)
    elif rate_scenario == "time-of-use":
        # Load in necessary data for the time-of-use rate
        # data_path = os.path.expandvars('$TESPDIR/examples/analysis/dsot/data') #SA
        tou_params = load_json(case_path, "time_of_use_parameters.json", False)

        # Determine the seasons under consideration in the time-of-use rate
        seasons_dict = {}
        for m in months:
            if tou_params["DSO_" + dso_num][m]["season"] in seasons_dict:
                seasons_dict[tou_params["DSO_" + dso_num][m]["season"]].append(m)
            else:
                seasons_dict[tou_params["DSO_" + dso_num][m]["season"]] = [m]

        # Obtain the DSO expenses (e.g., operational expenditures, capital expenditures)
        dso_expenses = get_total_dso_costs(
            case_path, dso_num, rate_scenario, seasons_dict
        )

        # Initialize some of the closed-form solution components
        total_weighted_consumption_tou_rc = {s: 0 for s in seasons_dict}
        total_weighted_consumption_tou_i = {s: 0 for s in seasons_dict}
        rev_demand_charge_tou_rc = {s: 0 for s in seasons_dict}
        rev_demand_charge_tou_i = {s: 0 for s in seasons_dict}
        rev_fixed_charge_tou_rc = {s: 0 for s in seasons_dict}
        rev_fixed_charge_tou_i = {s: 0 for s in seasons_dict}
        total_tier_credit_tou_rc = {s: 0 for s in seasons_dict}
        total_tier_credit_tou_i = {s: 0 for s in seasons_dict}

        # Iterate through each consumer as if they are all participating under 
        # the time-of-use rate
        for s in seasons_dict:
            for each in metadata["billingmeters"]:
                #SA: fixed charge is now based on tariff class START
                tariff_class = metadata["billingmeters"][each]["tariff_class"]
                fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
                #SA: fixed charge is now based on tariff class END

                # Calculate the necessary rate components for residential and commercial
                # consumers
                if metadata["billingmeters"][each]["tariff_class"] in [
                    "residential",
                    "commercial",
                ]:
                    # Update the total consumption for each consumer during each season
                    total_weighted_consumption_tou_rc[s] += sum(
                        sum(
                            tou_params["DSO_" + dso_num][m]["periods"][k]["ratio"]
                            * meter_df.loc[(each, k + "_kwh"), m]
                            for m in seasons_dict[s]
                        )
                        for k in tou_params["DSO_" + dso_num][m]["periods"].keys()
                    )

                    # Specify the demand charge based on the consumer's sector type
                    demand_charge = tariff["DSO_" + dso_num][
                        metadata["billingmeters"][each]["tariff_class"]
                    ]["demand_charge"]

                    # Update total revenue from demand charges for each consumer during 
                    # each season
                    rev_demand_charge_tou_rc[s] += demand_charge * sum(
                        meter_df.loc[(each, "max_kw"), m] for m in seasons_dict[s]
                    )

                    # Update total revenue from fixed charges for each consumer during 
                    # each season
                    rev_fixed_charge_tou_rc[s] += fixed_charge * len(seasons_dict[s])

                    # Update the total tier credit for each consumer during each season, 
                    # if the consumer qualifies
                    if metadata["billingmeters"][each]["tariff_class"] in [
                        "residential",
                        "commercial",
                    ]:
                        total_tier_credit_tou_rc[s] += sum(
                            calculate_tier_credit(
                                dso_num,
                                metadata["billingmeters"][each]["tariff_class"],
                                tariff,
                                meter_df.loc[(each, "kw-hr"), m],
                            )
                            for m in seasons_dict[s]
                        )

            # Calculate the necessary rate components for industrial consumers
            total_weighted_consumption_tou_i[s] += sum(
                sum(
                    tou_params["DSO_" + dso_num][m]["periods"][k]["ratio"]
                    * energy_sum_df.loc[("industrial", k + "_kwh"), m]
                    for m in seasons_dict[s]
                )
                for k in tou_params["DSO_" + dso_num][m]["periods"].keys()
            )
            rev_demand_charge_tou_i[s] = tariff["DSO_" + dso_num]["industrial"][
                "demand_charge"
            ] * sum(
                energy_sum_df.loc[("industrial", "demand_quantity"), m]
                for m in seasons_dict[s]
            )

            #SA: fixed charge is now based on tariff class START
            industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
            rev_fixed_charge_tou_i[s] = (
                industrial_fixed_charge * len(seasons_dict[s]) * num_ind_cust
            )
            # SA: fixed charge is now based on tariff class END

            total_tier_credit_tou_i[s] = sum(
                calculate_tier_credit(
                    dso_num,
                    "industrial",
                    tariff,
                    energy_sum_df.loc[("industrial", "kw-hr"), m],
                )
                for m in seasons_dict[s]
            )

            # Find the off-peak energy price for each season for the time-of-use rate,
            # assuming that each consumer is taking service under the time-of-use rate
            prices["tou_rate_" + s] = (
                dso_expenses[s]
                - sf
                * (
                    rev_demand_charge_tou_rc[s]
                    + rev_fixed_charge_tou_rc[s]
                    + total_tier_credit_tou_rc[s]
                )
                - rev_demand_charge_tou_i[s]
                - rev_fixed_charge_tou_i[s]
                - total_tier_credit_tou_i[s]
            ) / (
                sf * total_weighted_consumption_tou_rc[s]
                + total_weighted_consumption_tou_i[s]
            )

        # Initialize some of the closed-form solution components
        total_consumption_flat_rc = 0
        rev_energy_charge_tou = {s: 0 for s in seasons_dict}
        rev_demand_charge_flat_rc = 0
        rev_demand_charge_tou = {s: 0 for s in seasons_dict}
        rev_fixed_charge_flat_rc = 0
        rev_fixed_charge_tou = {s: 0 for s in seasons_dict}
        total_tier_credit_flat_rc = 0

        # Iterate through each consumer to allocate costs according to the tariff under 
        # which they take service
        for each in metadata["billingmeters"]:
            #SA: fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
            #SA: fixed charge is now based on tariff class END

            # Calculate the necessary rate components for residential and commercial
            # consumers
            if metadata["billingmeters"][each]["tariff_class"] in [
                "residential",
                "commercial",
            ]:
                if metadata["billingmeters"][each]["cust_participating"]:
                    for s in seasons_dict:
                        # Update the total revenue from energy charges for time-of-use
                        # consumers during each season
                        rev_energy_charge_tou[s] += sum(
                            sum(
                                prices["tou_rate_" + s]
                                * tou_params["DSO_" + dso_num][m]["periods"][k]["ratio"]
                                * meter_df.loc[(each, k + "_kwh"), m]
                                for m in seasons_dict[s]
                            )
                            for k in tou_params["DSO_" + dso_num][m]["periods"].keys()
                        )

                        # Calculate the consumer's tier credit (due to the declining 
                        # block rate), if the consumer is eligible
                        if metadata["billingmeters"][each]["tariff_class"] in [
                            "residential",
                            "commercial",
                        ]:
                            rev_energy_charge_tou[s] += sum(
                                calculate_tier_credit(
                                    dso_num,
                                    metadata["billingmeters"][each]["tariff_class"],
                                    tariff,
                                    meter_df.loc[(each, "kw-hr"), m],
                                )
                                for m in seasons_dict[s]
                            )

                        # Specify the demand charge based on the consumer's sector type
                        demand_charge = tariff["DSO_" + dso_num][
                            metadata["billingmeters"][each]["tariff_class"]
                        ]["demand_charge"]

                        # Update total revenue from demand charges for time-of-use 
                        # consumers during each season
                        rev_demand_charge_tou[s] += demand_charge * sum(
                            meter_df.loc[(each, "max_kw"), m] for m in seasons_dict[s]
                        )

                        # Update total revenue from fixed charges for time-of-use 
                        # consumers during each season
                        rev_fixed_charge_tou[s] += fixed_charge * len(seasons_dict[s])
                else:
                    # Update total consumption for the flat rate consumers
                    total_consumption_flat_rc += meter_df.loc[(each, "kw-hr"), "sum"]

                    # Specify the demand charge based on the consumer's sector type
                    demand_charge = tariff["DSO_" + dso_num][
                        metadata["billingmeters"][each]["tariff_class"]
                    ]["demand_charge"]

                    # Update total revenue from demand charges for the flat rate 
                    # consumers
                    rev_demand_charge_flat_rc += demand_charge * sum(
                        meter_df.loc[(each, "max_kw"), m] for m in months
                    )

                    # Update total revenue from fixed charges for the flat rate 
                    # consumers
                    rev_fixed_charge_flat_rc += fixed_charge * len(months)

                    # Update the total tier credit for the flat rate consumers, if the 
                    # consumer qualifies
                    if metadata["billingmeters"][each]["tariff_class"] in [
                        "residential",
                        "commercial",
                    ]:
                        total_tier_credit_flat_rc += sum(
                            calculate_tier_credit(
                                dso_num,
                                metadata["billingmeters"][each]["tariff_class"],
                                tariff,
                                meter_df.loc[(each, "kw-hr"), m],
                            )
                            for m in months
                        )

        # Calculate the necessary rate components for industrial consumers
        total_consumption_flat_i = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]
        rev_demand_charge_flat_i = tariff["DSO_" + dso_num]["industrial"][
            "demand_charge"
        ] * sum(energy_sum_df.loc[("industrial", "demand_quantity"), m] for m in months)

        #SA: fixed charge is now based on tariff class START
        industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
        rev_fixed_charge_flat_i = industrial_fixed_charge * len(months) * num_ind_cust
        #SA: fixed charge is now based on tariff class END

        total_tier_credit_flat_i = sum(
            calculate_tier_credit(
                dso_num,
                "industrial",
                tariff,
                energy_sum_df.loc[("industrial", "kw-hr"), m],
            )
            for m in months
        )

        # Calculate the total revenue obtained from consumers taking service under the 
        # time-of-use rate
        rev_total_tou = sum(
            rev_energy_charge_tou[s]
            + rev_demand_charge_tou[s]
            + rev_fixed_charge_tou[s]
            for s in seasons_dict
        )
            
        # Find the energy price for the flat rate
        prices["flat_rate"] = (
            sum(dso_expenses[s] for s in seasons_dict)
            - sf
            * (
                rev_total_tou
                + rev_demand_charge_flat_rc
                + rev_fixed_charge_flat_rc
                + total_tier_credit_flat_rc
            )
            - rev_demand_charge_flat_i
            - rev_fixed_charge_flat_i
            - total_tier_credit_flat_i
        ) / (sf * total_consumption_flat_rc + total_consumption_flat_i)
    elif rate_scenario == "subscription":
        # Load in necessary data for the time-of-use rate
        parent_path = os.path.dirname(case_path)  #SA
        tou_params = load_json(parent_path, "time_of_use_parameters.json", False) #SA

        # Create a mapping between month name and month number
        month_map = {
            "Jan": "01",
            "Feb": "02",
            "Mar": "03",
            "Apr": "04",
            "May": "05",
            "Jun": "06",
            "Jul": "07",
            "Aug": "08",
            "Sep": "09",
            "Oct": "10",
            "Nov": "11",
            "Dec": "12",
        }

        # Determine the seasons under consideration in the time-of-use rate
        seasons_dict = {}
        for m in months:
            if tou_params["DSO_" + dso_num][m]["season"] in seasons_dict:
                seasons_dict[tou_params["DSO_" + dso_num][m]["season"]].append(m)
            else:
                seasons_dict[tou_params["DSO_" + dso_num][m]["season"]] = [m]

        # Obtain the DSO expenses (e.g., operational expenditures, capital expenditures)
        dso_expenses = get_total_dso_costs(
            case_path, dso_num, rate_scenario, seasons_dict
        )

        # Load in the market data and convert to $/kWh
        da_lmp_stats = (
            pd.read_csv(
                os.path.join(case_path, "Annual_DA_LMP_Load_data.csv"), index_col=0
            )
            / 1000
        )

        #SA: START---Calculate volumetric rate for subscription using the same closed-form solution as the transactive case, forcing trans_cost_balance_method = "volumetric" and include_RT = False.
        # Calculate trans_volumetric_rate_for_sub using the same closed-form
        # solution as the transactive case, forcing trans_cost_balance_method
        # = "volumetric" and include_RT = False.
        dso_expenses_trans = get_total_dso_costs(case_path, dso_num, "transactive")

        total_consumption_trans_rc_sub = 0
        rev_DA_energy_charge_trans_rc_sub = 0
        rev_fixed_charge_trans_rc_sub = 0
        rev_DA_energy_charge_trans_i_sub = 0

        for each in metadata["billingmeters"]:
            # SA:826 fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            trans_fixed_charge_for_sub = get_base_connection_charge(tariff, dso_num, tariff_class)
            # SA:826 fixed charge is now based on tariff class END

            if metadata["billingmeters"][each]["tariff_class"] in ["residential", "commercial"]:
                total_consumption_trans_rc_sub += meter_df.loc[(each, "kw-hr"), "sum"]
                rev_fixed_charge_trans_rc_sub += trans_fixed_charge_for_sub * len(months)
                rev_DA_energy_charge_trans_rc_sub += (
                        trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                )
            elif metadata["billingmeters"][each]["tariff_class"] == "industrial":
                rev_DA_energy_charge_trans_i_sub += (
                        trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                )

        total_consumption_trans_i_sub = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]

        # SA:826 fixed charge is now based on tariff class START
        industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
        rev_fixed_charge_trans_i_sub = industrial_fixed_charge * len(months) * num_ind_cust
        # SA:826 fixed charge is now based on tariff class END

        indust_df_sub = load_indust_data(industrial_file, range(1, 2)) * 1000
        rev_DA_energy_charge_trans_i_sub += (
                indust_df_sub.loc[0, "Bus" + dso_num]
                * da_lmp_stats.loc[:, "da_lmp" + dso_num].sum()
        )

        trans_volumetric_rate_for_sub = (
                                                dso_expenses_trans
                                                - sf * (
                                                        rev_DA_energy_charge_trans_rc_sub
                                                        + rev_fixed_charge_trans_rc_sub
                                                )
                                                - (
                                                        rev_fixed_charge_trans_i_sub
                                                        + rev_DA_energy_charge_trans_i_sub
                                                )
                                        ) / (sf * total_consumption_trans_rc_sub + total_consumption_trans_i_sub)

        #SA: END---- Calculate volumetric rate for subscription using the same closed-form solution as the transactive case, forcing trans_cost_balance_method = "volumetric" and include_RT = False.
        
        # Initialize the demand and baseline demand profiles for their seasonal 
        # aggregation
        demand_df = {s: 0 for s in seasons_dict}
        bl_demand_df = {s: 0 for s in seasons_dict}

        # Initialize some of the closed-form solution components
        total_weighted_consumption_sub_rc = {s: 0 for s in seasons_dict}
        total_weighted_consumption_sub_i = {s: 0 for s in seasons_dict}
        total_unweighted_consumption_sub_i = {
            s: {m: 0 for m in seasons_dict[s]} for s in seasons_dict
        }
        rev_net_deviation_charge_sub_rc = {s: 0 for s in seasons_dict}
        rev_net_deviation_charge_sub_i = {s: 0 for s in seasons_dict}
        rev_demand_charge_sub_rc = {s: 0 for s in seasons_dict}
        rev_demand_charge_sub_i = {s: 0 for s in seasons_dict}
        rev_fixed_charge_sub_rc = {s: 0 for s in seasons_dict}
        rev_fixed_charge_sub_i = {s: 0 for s in seasons_dict}
        total_tier_credit_sub_rc = {s: 0 for s in seasons_dict}
        total_tier_credit_sub_i = {s: 0 for s in seasons_dict}

        # Iterate through each seasons that makes up separate TOU rates for the base subscription
        for s in seasons_dict:
            # Load in and combine the hourly baseline demand profiles and the hourly 
            # demand profiles for each month in the season being considered
            for m in seasons_dict[s]:
                #SA
                fname = (
                    "Substation_" + dso_num + "_baseline_demand_by_meter.h5"
                    if mult_case == "time_varying"
                    else "Substation_" + dso_num + "_baseline_demand_by_meter_" + mult_case + ".h5"
                )
                parent_path = os.path.dirname(case_path)  #SA

                if m == seasons_dict[s][0]:
                    bl_demand_df[s] = pd.read_hdf(
                        os.path.join(
                            base_case_path,
                            [
                                p
                                for p in os.listdir(parent_path)  #SA
                                if len(p) > 10
                                    if p[7:9] == month_map[m]
                            ][0],
                            "Substation_" + dso_num, fname, #SA
                        ),
                        key="demand",
                        mode="r",
                    )

                    #SA: Add a multiplier to the baseline demand
                    bl_demand_df[s] = bl_demand_df[s] * float(bl_demand_df_multiplier)

                    demand_df[s] = pd.read_hdf(
                        os.path.join(
                            parent_path,  #SA
                            [
                                p
                                for p in os.listdir(parent_path)  #SA
                                if len(p) > 10
                                    if p[7:9] == month_map[m]
                            ][0],
                            "Substation_" + dso_num,
                            "Substation_" + dso_num + "_demand_by_meter.h5",
                        ),
                        key="demand",
                        mode="r",
                    )
                else:
                    #SA
                    new_bl = pd.read_hdf(
                        os.path.join(
                            base_case_path,
                            [
                                p
                                for p in os.listdir(parent_path)  #SA
                                if len(p) > 10
                                    if p[7:9] == month_map[m]
                            ][0],
                            "Substation_" + dso_num,
                            fname,
                        ),
                        key="demand",
                        mode="r",
                    )
                    new_bl = new_bl * float(bl_demand_df_multiplier)
                    bl_demand_df[s] = pd.concat([bl_demand_df[s], new_bl])

                    demand_df[s] = pd.concat(
                        [
                            demand_df[s],
                            pd.read_hdf(
                                os.path.join(
                                    parent_path,  #SA
                                    [
                                        p
                                        for p in os.listdir(parent_path)  #SA
                                        if len(p) > 10
                                        if p[7:9] == month_map[m]
                                    ][0],
                                    "Substation_" + dso_num,
                                    "Substation_" + dso_num + "_demand_by_meter.h5",
                                ),
                                key="demand",
                                mode="r",
                            ),
                        ]
                    )

            # For each customer calculate the necessary rate components for the metered consumers
            for each in metadata["billingmeters"]:
                #SA: fixed charge is now based on tariff class START
                tariff_class = metadata["billingmeters"][each]["tariff_class"]
                fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
                #SA: fixed charge is now based on tariff class END

                if metadata["billingmeters"][each]["tariff_class"] in [
                    "residential",
                    "commercial",
                ]:
                    # Update the total weighted consumption for each residential and
                    # commercial consumer during each season
                    total_weighted_consumption_sub_rc[s] += sum(
                        tou_params["DSO_" + dso_num][seasons_dict[s][0]]["periods"][k][
                            "ratio"
                        ]
                        * sum(
                            bl_demand_df[s]
                            .loc[:, each]
                            .between_time(
                                str(
                                    tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                        "periods"
                                    ][k]["hour_start"][h]
                                )
                                + ":00",
                                str(
                                    tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                        "periods"
                                    ][k]["hour_end"][h]
                                )
                                + ":00"
                                if tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                    "periods"
                                ][k]["hour_end"][h]
                                != 24
                                else "0:00",
                                inclusive="left",
                            )
                            .sum()
                            for h in range(
                                len(
                                    tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                        "periods"
                                    ][k]["hour_start"]
                                )
                            )
                        )
                        for k in tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                            "periods"
                        ].keys()
                    )

                    # Update the total revenue from demand charges for each residential
                    # and commercial consumer during each season
                    rev_demand_charge_sub_rc[s] += tariff["DSO_" + dso_num][
                        metadata["billingmeters"][each]["tariff_class"]
                    ]["demand_charge"] * sum(
                        bl_demand_df[s][
                            bl_demand_df[s].index.month == int(month_map[m])
                        ]
                        .loc[:, each]
                        .max()
                        for m in seasons_dict[s]
                    )

                    # Update total revenue from fixed charges for each residential and 
                    # commercial consumer during each season
                    rev_fixed_charge_sub_rc[s] += fixed_charge * len(seasons_dict[s])

                    # Update the total revenue from the net deviation charges for each
                    # residential and commercial consumer during each season
                    rev_net_deviation_charge_sub_rc[s] += sum(
                        (da_lmp_stats.loc[str(t), "da_lmp" + dso_num] +
                         da_lmp_stats.loc[str(t), " Adder"] + trans_volumetric_rate_for_sub) #SA
                        * (demand_df[s].loc[t, each] - bl_demand_df[s].loc[t, each])
                        for t in demand_df[s].index
                    )

                    # Update the total tier credit for each consumer during each season,
                    # if the consumer qualifies
                    if metadata["billingmeters"][each]["tariff_class"] in [
                        "residential",
                        "commercial",
                    ]:
                        total_tier_credit_sub_rc[s] += sum(
                            calculate_tier_credit(
                                dso_num,
                                metadata["billingmeters"][each]["tariff_class"],
                                tariff,
                                bl_demand_df[s][
                                    bl_demand_df[s].index.month == int(month_map[m])
                                ]
                                .loc[:, each]
                                .sum(),
                            )
                            for m in seasons_dict[s]
                        )
                elif metadata["billingmeters"][each]["tariff_class"] == "industrial":
                    # Update the total weighted consumption for each industrial consumer
                    # during each season
                    total_weighted_consumption_sub_i[s] += sum(
                        tou_params["DSO_" + dso_num][seasons_dict[s][0]]["periods"][k][
                            "ratio"
                        ]
                        * sum(
                            bl_demand_df[s]
                            .loc[:, each]
                            .between_time(
                                str(
                                    tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                        "periods"
                                    ][k]["hour_start"][h]
                                )
                                + ":00",
                                str(
                                    tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                        "periods"
                                    ][k]["hour_end"][h]
                                )
                                + ":00"
                                if tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                    "periods"
                                ][k]["hour_end"][h]
                                != 24
                                else "0:00",
                                inclusive="left",
                            )
                            .sum()
                            for h in range(
                                len(
                                    tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                        "periods"
                                    ][k]["hour_start"]
                                )
                            )
                        )
                        for k in tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                            "periods"
                        ].keys()
                    )

                    # Specify the demand charge based on the consumer's sector type
                    demand_charge = tariff["DSO_" + dso_num][
                        metadata["billingmeters"][each]["tariff_class"]
                    ]["demand_charge"]

                    # Update the total revenue from demand charges for each industrial
                    # consumer during each season
                    rev_demand_charge_sub_i[s] += demand_charge * sum(
                        bl_demand_df[s][bl_demand_df[s].index.month == int(month_map[m])]
                        .loc[:, each]
                        .max()
                        for m in seasons_dict[s]
                    )

                    # Update the total revenue from the net deviation charges for each
                    # industrial consumer during each season
                    rev_net_deviation_charge_sub_i[s] += sum(
                        (da_lmp_stats.loc[str(t), "da_lmp" + dso_num] +
                         da_lmp_stats.loc[str(t), " Adder"] + trans_volumetric_rate_for_sub) #SA
                        * (demand_df[s].loc[t, each] - bl_demand_df[s].loc[t, each])
                        for t in demand_df[s].index
                    )

                    # Update the total unweighted consumption for each industrial
                    # consumer during each month of each season
                    for m in seasons_dict[s]:
                        total_unweighted_consumption_sub_i[s][m] += (
                            bl_demand_df[s][bl_demand_df[s].index.month == int(month_map[m])]
                            .loc[:, each]
                            .sum()
                        )

            # Calculate the necessary rate components for industrial consumers
            indust_df = load_indust_data(industrial_file, range(1, 2)) * 1000
            for k in tou_params["DSO_" + dso_num][seasons_dict[s][0]]["periods"].keys():
                num_hours = 0
                for i in range(len(tou_params["DSO_" + dso_num][seasons_dict[s][0]]["periods"][k]["hour_start"])):
                    num_hours += (
                        tou_params["DSO_" + dso_num][seasons_dict[s][0]]["periods"][k]["hour_end"][i]
                        - tou_params["DSO_" + dso_num][seasons_dict[s][0]]["periods"][k]["hour_start"][i]
                    )
                total_weighted_consumption_sub_i[s] += (
                    tou_params["DSO_" + dso_num][seasons_dict[s][0]]["periods"][k]["ratio"]
                    * indust_df.loc[0, "Bus" + dso_num]
                    * bl_demand_df[s].shape[0]
                    * num_hours / 24
                )
            rev_demand_charge_sub_i[s] += (
                tariff["DSO_" + dso_num]["industrial"]["demand_charge"]
                * len(seasons_dict[s])
                * indust_df.loc[0, "Bus" + dso_num]
            )

            #SA:  fixed charge is now based on tariff class START
            industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
            rev_fixed_charge_sub_i[s] = industrial_fixed_charge * len(seasons_dict[s]) * num_ind_cust
            #SA: fixed charge is now based on tariff class END

            total_tier_credit_sub_i[s] = sum(
                calculate_tier_credit(
                    dso_num,
                    "industrial",
                    tariff,
                    total_unweighted_consumption_sub_i[s][m]
                    + bl_demand_df[s][
                        bl_demand_df[s].index.month == int(month_map[m])
                    ].shape[0]
                    * indust_df.loc[0, "Bus" + dso_num],
                )
                for m in seasons_dict[s]
            )


            # Find the off-peak energy price for each season for the time-of-use rate,
            # assuming that each consumer is taking service under the subscription rate
            prices["subscription_rate_" + s] = (
                dso_expenses[s]
                - sf
                * (
                    rev_net_deviation_charge_sub_rc[s]
                    + rev_demand_charge_sub_rc[s]
                    + rev_fixed_charge_sub_rc[s]
                    + total_tier_credit_sub_rc[s])
                -(
                    rev_net_deviation_charge_sub_i[s]
                    + rev_demand_charge_sub_i[s]
                    + rev_fixed_charge_sub_i[s]
                    + total_tier_credit_sub_i[s]
                )
            ) / (
                sf
                * total_weighted_consumption_sub_rc[s]
                    + total_weighted_consumption_sub_i[s]
            )

        # Initialize some of the closed-form solution components
        total_consumption_flat_rc = 0
        rev_energy_charge_sub = {s: 0 for s in seasons_dict}
        rev_demand_charge_flat_rc = 0
        rev_demand_charge_sub = {s: 0 for s in seasons_dict}
        rev_fixed_charge_flat_rc = 0
        rev_fixed_charge_sub = {s: 0 for s in seasons_dict}
        total_tier_credit_flat_rc = 0
        rev_net_deviation_charge_sub = {s: 0 for s in seasons_dict}

        # Iterate through each consumer to allocate costs according to the tariff under 
        # which they take service
        for each in metadata["billingmeters"]:
            #SA: fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
            #SA: fixed charge is now based on tariff class END
            # Calculate the necessary rate components for residential and commercial 
            # consumers
            if metadata["billingmeters"][each]["tariff_class"] in [
                "residential",
                "commercial",
            ]:
                if metadata["billingmeters"][each]["cust_participating"]:
                    for s in seasons_dict:
                        # Update the total revenue from the net deviation charges for 
                        # subscription consumers during each season
                        rev_net_deviation_charge_sub[s] += sum(
                            (da_lmp_stats.loc[str(t), "da_lmp" + dso_num] +
                             da_lmp_stats.loc[str(t), " Adder"] + trans_volumetric_rate_for_sub) #SA
                            * (demand_df[s].loc[t, each] - bl_demand_df[s].loc[t, each])
                            for t in demand_df[s].index
                        )

                        # Update the total revenue from energy charges for subscription
                        # consumers durng each season
                        rev_energy_charge_sub[s] += sum(
                            prices["subscription_rate_" + s]
                            * tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                "periods"
                            ][k]["ratio"]
                            * sum(
                                bl_demand_df[s]
                                .loc[:, each]
                                .between_time(
                                    str(
                                        tou_params["DSO_" + dso_num][
                                            seasons_dict[s][0]
                                        ]["periods"][k]["hour_start"][h]
                                    )
                                    + ":00",
                                    str(
                                        tou_params["DSO_" + dso_num][
                                            seasons_dict[s][0]
                                        ]["periods"][k]["hour_end"][h]
                                    )
                                    + ":00"
                                    if tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                        "periods"
                                    ][k]["hour_end"][h]
                                    != 24
                                    else "0:00",
                                    inclusive="left",
                                )
                                .sum()
                                for h in range(
                                    len(
                                        tou_params["DSO_" + dso_num][
                                            seasons_dict[s][0]
                                        ]["periods"][k]["hour_start"]
                                    )
                                )
                            )
                            for k in tou_params["DSO_" + dso_num][seasons_dict[s][0]][
                                "periods"
                            ].keys()
                        )

                        # Calculate the consumer's tier credit (due to the declining 
                        # block rate), if the consumer is eligible
                        if metadata["billingmeters"][each]["tariff_class"] in [
                            "residential",
                            "commercial",
                        ]:
                            rev_energy_charge_sub[s] += sum(
                                calculate_tier_credit(
                                    dso_num,
                                    metadata["billingmeters"][each]["tariff_class"],
                                    tariff,
                                    bl_demand_df[s][
                                        bl_demand_df[s].index.month == int(month_map[m])
                                    ]
                                    .loc[:, each]
                                    .sum(),
                                )
                                for m in seasons_dict[s]
                            )

                        # Specify the demand charge based on the consumer's sector type
                        demand_charge = tariff["DSO_" + dso_num][
                            metadata["billingmeters"][each]["tariff_class"]
                        ]["demand_charge"]

                        # Update the total revenue from demand charges for subscription
                        # consumers during each season
                        rev_demand_charge_sub[s] += demand_charge * sum(
                            bl_demand_df[s][
                                bl_demand_df[s].index.month == int(month_map[m])
                            ]
                            .loc[:, each]
                            .max()
                            for m in seasons_dict[s]
                        )

                        # Update total revenue from fixed charges for subscription 
                        # consumers during each season
                        rev_fixed_charge_sub[s] += fixed_charge * len(seasons_dict[s])
                else:
                     # Update total consumption for the flat rate consumers
                    total_consumption_flat_rc += meter_df.loc[(each, "kw-hr"), "sum"]

                    # Specify the demand charge based on the consumer's sector type
                    demand_charge = tariff["DSO_" + dso_num][
                        metadata["billingmeters"][each]["tariff_class"]
                    ]["demand_charge"]

                    # Update total revenue from demand charges for the flat rate 
                    # consumers
                    rev_demand_charge_flat_rc += demand_charge * sum(
                        meter_df.loc[(each, "max_kw"), m] for m in months
                    )

                    # Update total revenue from fixed charges for the flat rate 
                    # consumers
                    rev_fixed_charge_flat_rc += fixed_charge * len(months)

                    # Update the total tier credit for the flat rate consumers, if the 
                    # consumer qualifies
                    if metadata["billingmeters"][each]["tariff_class"] in [
                        "residential",
                        "commercial",
                    ]:
                        total_tier_credit_flat_rc += sum(
                            calculate_tier_credit(
                                dso_num,
                                metadata["billingmeters"][each]["tariff_class"],
                                tariff,
                                meter_df.loc[(each, "kw-hr"), m],
                            )
                            for m in months
                        )

        # Calculate the necessary rate components for industrial consumers
        total_consumption_flat_i = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]
        rev_demand_charge_flat_i = tariff["DSO_" + dso_num]["industrial"][
            "demand_charge"
        ] * sum(energy_sum_df.loc[("industrial", "demand_quantity"), m] for m in months)

        #SA: fixed charge is now based on tariff class START
        industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
        rev_fixed_charge_flat_i = industrial_fixed_charge * len(months) * num_ind_cust
        #SA: fixed charge is now based on tariff class END

        total_tier_credit_flat_i = sum(
            calculate_tier_credit(
                dso_num,
                "industrial",
                tariff,
                energy_sum_df.loc[("industrial", "kw-hr"), m],
            )
            for m in months
        )

        # Calculate the total revenue obtained from consumers taking service under the 
        # subscription rate
        rev_total_sub = sum(
            rev_net_deviation_charge_sub[s]
            + rev_energy_charge_sub[s]
            + rev_demand_charge_sub[s]
            + rev_fixed_charge_sub[s]
            for s in seasons_dict
        )

        # Find the energy price for the flat rate
        prices["flat_rate"] = (
            sum(dso_expenses[s] for s in seasons_dict)
            - sf
            * (
                rev_total_sub
                + rev_demand_charge_flat_rc
                + rev_fixed_charge_flat_rc
                + total_tier_credit_flat_rc
            )
            - rev_demand_charge_flat_i
            - rev_fixed_charge_flat_i
            - total_tier_credit_flat_i
        ) / (sf * total_consumption_flat_rc + total_consumption_flat_i)

        #SA: START---- Save the subscription rate design for later use by the option design
        design = {
            "dso_num": str(dso_num),
            "created": str(datetime.datetime.now()),
            "mult_case": mult_case,
            "bl_demand_df_multiplier": float(bl_demand_df_multiplier),
            "fixed_charge_factor": str(fixed_charge_factor),  #SA: options
            "price_units": "$/kWh",
            "seasons": {s: list(seasons_dict[s]) for s in seasons_dict},
            "flat_rate": float(prices["flat_rate"]),
            "trans_volumetric_rate_for_sub": float(trans_volumetric_rate_for_sub),
            "subscription_rate": {
                s: float(prices["subscription_rate_" + s]) for s in seasons_dict
            },
            "dso_expenses": {s: float(dso_expenses[s]) for s in seasons_dict},
            "market_price": {},
        }

        for s in seasons_dict:
            time_keys = [str(t) for t in demand_df[s].index]
            design["market_price"][s] = {
                "time": time_keys,
                "da_lmp": da_lmp_stats.loc[time_keys, "da_lmp" + dso_num].tolist(),
                "adder": da_lmp_stats.loc[time_keys, " Adder"].tolist(),
                "market_price": (
                        da_lmp_stats.loc[time_keys, "da_lmp" + dso_num].to_numpy(float)
                        + da_lmp_stats.loc[time_keys, " Adder"].to_numpy(float)
                        + float(trans_volumetric_rate_for_sub)
                ).tolist(),
            }

        design_path = os.path.join(
            case_path, "DSO_" + dso_num + "_subscription_rate_design.json"
        )
        with open(design_path, "w") as fp:
            json.dump(design, fp, indent=2)
        print("Subscription rate design saved to:\n" + design_path)

        # Plot the hourly price components saved in the rate design
        plot_rows = []
        for s in seasons_dict:
            plot_rows.append(pd.DataFrame({
                "time": pd.to_datetime(design["market_price"][s]["time"]),
                "season": s,
                "lmp": design["market_price"][s]["da_lmp"],
                "adder": design["market_price"][s]["adder"],
                "market_price": design["market_price"][s]["market_price"],
                "transactive_rate": float(trans_volumetric_rate_for_sub),
                "subscription_price": float(prices["subscription_rate_" + s]),
                "flat_rate": float(prices["flat_rate"]),
            }))
        price_df = (
            pd.concat(plot_rows, ignore_index=True)
            .sort_values("time")
            .reset_index(drop=True)
        )

        price_df.to_csv(
            os.path.join(case_path,
                         "DSO_" + dso_num + "_subscription_price_components.csv"),
            index=False,
        )

        # Larger, more readable fonts
        plt.rcParams.update({
            "font.size": 15,
            "axes.titlesize": 18,
            "axes.labelsize": 16,
            "xtick.labelsize": 14,
            "ytick.labelsize": 14,
            "legend.fontsize": 14,
        })

        fig, ax = plt.subplots(figsize=(16, 8))

        ax.plot(price_df["time"], price_df["market_price"],
                linewidth=0.9, color="tab:blue", label="Market price")
        ax.plot(price_df["time"], price_df["lmp"],
                linewidth=0.7, color="tab:gray", alpha=0.85, label="DA LMP")
        ax.plot(price_df["time"], price_df["adder"],
                linewidth=0.9, color="tab:purple", label="Adder")
        ax.plot(price_df["time"], price_df["transactive_rate"],
                linewidth=2.0, color="tab:green", linestyle=":",
                label="Transactive volumetric rate")
        ax.plot(price_df["time"], price_df["subscription_price"],
                linewidth=2.5, color="red", drawstyle="steps-post",
                label="Subscription price (seasonal)")

        # Crop the y-axis to the bulk of the data so rare spikes do not
        # compress everything else. The true peak is annotated below.
        series = ["market_price", "lmp", "adder",
                  "transactive_rate", "subscription_price"]
        y_hi = float(np.nanpercentile(
            price_df[series].to_numpy(dtype=float), 99.9))
        y_lo = float(np.nanmin(price_df[series].to_numpy(dtype=float)))
        pad = 0.08 * (y_hi - y_lo)
        ax.set_ylim(min(0.0, y_lo - pad), y_hi + pad)

        true_max = float(price_df[series].to_numpy(dtype=float).max())
        if true_max > y_hi:
            n_clipped = int(
                (price_df[series].to_numpy(dtype=float) > y_hi).sum())
            ax.text(
                0.99, 0.97,
                f"y-axis cropped at ${y_hi:.3f}/kWh\n"
                f"true peak ${true_max:.3f}/kWh  ({n_clipped} points above)",
                transform=ax.transAxes, ha="right", va="top", fontsize=13,
                bbox=dict(boxstyle="round,pad=0.4", facecolor="lightyellow",
                          edgecolor="gray", alpha=0.9),
            )

        ax.set_xlabel("Time")
        ax.set_ylabel("Price ($/kWh)")
        ax.set_title(
            f"DSO {dso_num}: hourly price components\n"
            "market = DA LMP + adder + transactive volumetric rate"
        )
        ax.grid(alpha=0.3)
        ax.legend(ncol=2, loc="upper left", framealpha=0.9)

        fig.tight_layout()
        plot_path = os.path.join(
            case_path, "DSO_" + dso_num + "_subscription_price_components.png"
        )
        fig.savefig(plot_path, dpi=300, bbox_inches="tight")
        plt.close(fig)
        print("Price component plot saved to:\n" + plot_path)
    #SA: END---- Save the subscription rate design for later use by the option design

    #SA: options design START
    elif rate_scenario == "options":
        # Reads the subscription rate design written by the subscription run.
        # Contains no subscription closed-form math. Demand profiles are
        # loaded independently. The Subscription folder is READ-ONLY here.
        sub_case_path = str(Path(*[
            "Subscription" if p == "Options" else p
            for p in Path(case_path).parts
        ])) 
        design_file = os.path.join(
            sub_case_path, "DSO_" + dso_num + "_subscription_rate_design.json"
        )
        if not os.path.isfile(design_file):
            case_label = os.path.basename(case_path.rstrip("\\/"))
            raise FileNotFoundError(
                "Subscription rate design not found for case: " + case_label
                + "\n  Expected folder: " + sub_case_path
                + "\n  Expected file:   DSO_" + dso_num
                + "_subscription_rate_design.json"
                + "\n  Folder exists:   " + str(os.path.isdir(sub_case_path))
                + "\nRun the subscription case for '" + case_label
                + "' first (same mult_case, bl_mult, and fixed_charge_factor)."
            )
        with open(design_file, "r") as fp:
            design = json.load(fp)
        print("Option design reading subscription rates from:\n" + design_file)

        # Guard against pairing a strike with a different baseline variant
        if design.get("mult_case") != mult_case:
            raise ValueError(
                f"mult_case mismatch: the subscription design was built with "
                f"'{design.get('mult_case')}' but this options run uses "
                f"'{mult_case}'. The strike and the option volume must come "
                "from the same baseline variant.")
        if abs(float(design.get("bl_demand_df_multiplier", 1.0))
               - float(bl_demand_df_multiplier)) > 1e-12:
            raise ValueError(
                f"bl_mult mismatch: the design has "
                f"{design.get('bl_demand_df_multiplier')} but this run uses "
                f"{bl_demand_df_multiplier}.")

        # All option design outputs are written to the Options case folder
        out_path = case_path
        print("Option design outputs will be written to:\n" + out_path)

        # Pull everything needed from the artifact
        seasons_dict = {s: list(design["seasons"][s]) for s in design["seasons"]}
        prices["flat_rate"] = float(design["flat_rate"])
        trans_volumetric_rate_for_sub = float(design["trans_volumetric_rate_for_sub"])
        dso_expenses = {s: float(design["dso_expenses"][s]) for s in seasons_dict}
        for s in seasons_dict:
            prices["subscription_rate_" + s] = float(design["subscription_rate"][s])

        # Load the hourly per-meter demand and baseline demand independently
        demand_df, bl_demand_df = load_seasonal_demand_profiles(
            case_path,
            base_case_path,
            dso_num,
            seasons_dict,
            mult_case=mult_case,
            bl_demand_df_multiplier=bl_demand_df_multiplier,
        )

        # Align the saved market price to this run's demand index
        market_price = {}
        for s in seasons_dict:
            lookup = dict(
                zip(
                    design["market_price"][s]["time"],
                    design["market_price"][s]["market_price"],
                )
            )
            keys = [str(t) for t in demand_df[s].index]
            missing = [k for k in keys if k not in lookup]
            if missing:
                raise KeyError(
                    "Saved market price is missing "
                    + str(len(missing))
                    + " timestamps for season "
                    + s
                    + " (first: "
                    + missing[0]
                    + "). The subscription and options runs may cover "
                    "different months."
                )
            market_price[s] = np.array([lookup[k] for k in keys], dtype=float)

        # SA: options -- ladder and billing choice come from the module-level
        # OPTION_* constants defined above design_option_tariff_from_design.
        option_design_df, option_prices, option_trajectory_df = (
            design_option_tariff_from_design(
                out_path,
                dso_num,
                metadata,
                design,
                market_price,
                demand_df,
                bl_demand_df,
                seasons_dict,
                sf,
                industrial_file, 
                tariff,            
                meter_df,          
                energy_sum_df,    
                months,           
                num_ind_cust,     
                scan_multipliers=None,
                step=OPTION_MULTIPLIER_STEP,
                max_multiplier=OPTION_MULTIPLIER_MAX,
                headroom=OPTION_PRICE_HEADROOM,
                billed_multiplier=OPTION_BILLED_MULTIPLIER,
            )
        )
        for s in seasons_dict:
            prices["option_rate_" + s] = option_prices[s]
    #SA: options design END

    elif rate_scenario == "transactive":
        # Load in necessary data for the transactive rate
        if trans_cost_balance_method in [None, "volumetric"]:
            trans_fixed_charge = tariff["DSO_" + dso_num]["transactive_connection_charge"]
        elif trans_cost_balance_method == "fixed":
            trans_vol_charge = tariff["DSO_" + dso_num]["transactive_dist_rate"]

        # Obtain the DSO expenses (e.g., operational expenditures, capital expenditures)
        dso_expenses = get_total_dso_costs(case_path, dso_num, rate_scenario)

        # Initialize some of the closed-form solution components
        total_consumption_trans_rc = 0
        total_consumption_trans_i = 0
        total_consumers_trans_rc = 0
        total_consumers_trans_i = 0
        rev_DA_energy_charge_trans_rc = 0
        rev_DA_energy_charge_trans_i = 0
        rev_RT_energy_charge_trans_rc = 0
        rev_RT_energy_charge_trans_i = 0
        rev_volumetric_charge_trans_rc = 0
        rev_volumetric_charge_trans_i = 0
        rev_fixed_charge_trans_rc = 0
        rev_fixed_charge_trans_i = 0

        # Iterate through each consumer to find certain components
        for each in metadata["billingmeters"]:
            #SA: fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
            #SA: fixed charge is now based on tariff class END
            # Calculate the necessary rate components for residential and commercial 
            # consumers
            if metadata["billingmeters"][each]["tariff_class"] in ["residential", "commercial"]:
                if trans_cost_balance_method in [None, "volumetric"]:
                    # Update the total consumption
                    total_consumption_trans_rc += meter_df.loc[(each, "kw-hr"), "sum"]

                    # Update the total revenue from fixed charges
                    rev_fixed_charge_trans_rc += trans_fixed_charge * len(months)
                elif trans_cost_balance_method == "fixed":
                    # Update the total number of consumers
                    total_consumers_trans_rc += 1 * \
                    tariff["DSO_" + dso_num][metadata["billingmeters"][each]["tariff_class"]]["connection_charge_multiplier"]

                    # Update the total revenue from volumetric charges
                    rev_volumetric_charge_trans_rc += (
                        meter_df.loc[(each, "kw-hr"), "sum"] * trans_vol_charge
                    )

                # Update the total revenue from DA energy charges
                rev_DA_energy_charge_trans_rc += (
                    trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                )

                # Update the total revenue from RT energy charges
                if include_RT:
                    rev_RT_energy_charge_trans_rc += (
                        trans_df.loc[(each, "RT_cost"), "sum"] * trans_retail_scale
                    )

            elif metadata["billingmeters"][each]["tariff_class"] == "industrial":
                # Update the total revenue from DA energy charges
                rev_DA_energy_charge_trans_i += (
                    trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                )

                # Update the total revenue from RT energy charges
                if include_RT:
                    rev_RT_energy_charge_trans_i += (
                        trans_df.loc[(each, "RT_cost"), "sum"] * trans_retail_scale
                    )

        # Calculate the necessary rate components for industrial consumers
        if trans_cost_balance_method in [None, "volumetric"]:
            total_consumption_trans_i = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]
            rev_fixed_charge_trans_i = trans_fixed_charge * len(months) * num_ind_cust
        elif trans_cost_balance_method == "fixed":
            total_consumers_trans_i = num_ind_cust * tariff["DSO_" + dso_num]["industrial"]["connection_charge_multiplier"]
            rev_volumetric_charge_trans_i = (
                energy_sum_df.loc[("industrial", "kw-hr"), "sum"] * trans_vol_charge
            )
        da_lmp_stats = (
            pd.read_csv(
                os.path.join(case_path, "Annual_DA_LMP_Load_data.csv"), index_col=0
            )
            / 1000
        )
        # TODO: need to fix scaling for when there will be industrial customers in GLD.  The fixed industrial load
        #  includes the scaling factor effect but this is adding to any GLD load that does not.
        indust_df = load_indust_data(industrial_file, range(1, 2)) * 1000
        rev_DA_energy_charge_trans_i += (
            indust_df.loc[0, "Bus" + dso_num]
            * da_lmp_stats.loc[:, "da_lmp" + dso_num].sum()
        )

        # Find the volumetric price or the fixed charge for the transactive rate,
        # assuming that each consumer is taking service under the transactive rate
        if trans_cost_balance_method in [None, "volumetric"]:
            prices["transactive_volumetric_rate"] = (
                dso_expenses
                - sf
                * (
                    rev_DA_energy_charge_trans_rc
                    + rev_RT_energy_charge_trans_rc
                    + rev_fixed_charge_trans_rc
                )
                - (
                    rev_fixed_charge_trans_i
                  + rev_DA_energy_charge_trans_i
                  + rev_RT_energy_charge_trans_i
                )
            ) / (sf * total_consumption_trans_rc + total_consumption_trans_i)
        elif trans_cost_balance_method == "fixed":
            prices["transactive_fixed_charge"] = (
                dso_expenses
                - sf
                * (
                    rev_DA_energy_charge_trans_rc
                    + rev_RT_energy_charge_trans_rc
                    + rev_volumetric_charge_trans_rc
                    + rev_RT_energy_charge_trans_i
                )
                - (rev_volumetric_charge_trans_i
                + rev_DA_energy_charge_trans_i)
            ) / (12 * (sf * total_consumers_trans_rc + total_consumers_trans_i))

        # Initialize some of the closed-form solution components
        total_consumption_flat_rc = 0
        rev_demand_charge_flat_rc = 0
        rev_fixed_charge_flat_rc = 0
        total_tier_credit_flat_rc = 0
        rev_DA_energy_charge_trans = 0
        rev_RT_energy_charge_trans = 0
        rev_volumetric_charge_trans = 0
        rev_fixed_charge_trans = 0

        # Iterate through each consumer to allocate costs according to the tariff under 
        # which they take service
        for each in metadata["billingmeters"]:
            #SA: fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
            #SA: fixed charge is now based on tariff class END

            # Calculate the necessary rate components for residential and commercial
            # consumers
            if metadata["billingmeters"][each]["tariff_class"] in [
                "residential",
                "commercial",
            ]:
                if metadata["billingmeters"][each]["cust_participating"]:
                    # Calculate the consumer's market-related charges under the 
                    # transactive tariff
                    rev_DA_energy_charge_trans += (
                        trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                    )
                    if include_RT:
                        rev_RT_energy_charge_trans += (
                                trans_df.loc[(each, "RT_cost"), "sum"] * trans_retail_scale
                        )

                    # Calculate the consumer's volumetric charge and fixed charge under
                    # the transactive tariff depending on the cost balance method
                    if trans_cost_balance_method in [None, "volumetric"]:
                        rev_volumetric_charge_trans += (
                            meter_df.loc[(each, "kw-hr"), "sum"]
                            * prices["transactive_volumetric_rate"]
                        )
                        rev_fixed_charge_trans += trans_fixed_charge * len(months)
                    elif trans_cost_balance_method == "fixed":
                        rev_volumetric_charge_trans += (
                            meter_df.loc[(each, "kw-hr"), "sum"] * trans_vol_charge
                        )
                        rev_fixed_charge_trans += prices["transactive_fixed_charge"] * len(months) * \
                            tariff["DSO_" + dso_num][metadata["billingmeters"][each]["tariff_class"]]["connection_charge_multiplier"]
                else:
                    # Update total consumption for the flat rate consumers
                    total_consumption_flat_rc += meter_df.loc[(each, "kw-hr"), "sum"]

                    # Specify the demand charge based on the consumer's sector type
                    demand_charge = tariff["DSO_" + dso_num][
                        metadata["billingmeters"][each]["tariff_class"]
                    ]["demand_charge"]

                    # Update total revenue from demand charges for the flat rate 
                    # consumers
                    rev_demand_charge_flat_rc += demand_charge * sum(
                        meter_df.loc[(each, "max_kw"), m] for m in months
                    )

                    # Update total revenue from fixed charges for the flat rate 
                    # consumers
                    # if trans_cost_balance_method in [None, "volumetric"]:
                    #     rev_fixed_charge_flat_rc += trans_fixed_charge * len(months)
                    # elif trans_cost_balance_method == "fixed":
                    rev_fixed_charge_flat_rc += fixed_charge * len(months)
                    # Update the total tier credit for the flat rate consumers, if the 
                    # consumer qualifies
                    if metadata["billingmeters"][each]["tariff_class"] in [
                        "residential",
                        "commercial",
                    ]:
                        total_tier_credit_flat_rc += sum(
                            calculate_tier_credit(
                                dso_num,
                                metadata["billingmeters"][each]["tariff_class"],
                                tariff,
                                meter_df.loc[(each, "kw-hr"), m],
                            )
                            for m in months
                        )

        # Calculate the necessary rate components for industrial consumers
        total_consumption_flat_i = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]
        rev_demand_charge_flat_i = tariff["DSO_" + dso_num]["industrial"][
            "demand_charge"
        ] * sum(energy_sum_df.loc[("industrial", "demand_quantity"), m] for m in months)

        #SA: fixed charge is now based on tariff class START
        industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
        rev_fixed_charge_flat_i = industrial_fixed_charge * len(months) * num_ind_cust
        #SA: fixed charge is now based on tariff class END

        total_tier_credit_flat_i = sum(
            calculate_tier_credit(
                dso_num,
                "industrial",
                tariff,
                energy_sum_df.loc[("industrial", "kw-hr"), m],
            )
            for m in months
        )

        # Calculate the total revenue obtained from consumers taking service under the 
        # transactive rate
        rev_total_trans = (
            rev_DA_energy_charge_trans
            + rev_RT_energy_charge_trans
            + rev_volumetric_charge_trans
            + rev_fixed_charge_trans
        )
            
        # Find the energy price for the flat rate
        prices["flat_rate"] = (
            dso_expenses
            - sf
            * (
                rev_total_trans
                + rev_demand_charge_flat_rc
                + rev_fixed_charge_flat_rc
                + total_tier_credit_flat_rc
            )
            - rev_demand_charge_flat_i
            - rev_fixed_charge_flat_i
            - total_tier_credit_flat_i
        ) / (sf * total_consumption_flat_rc + total_consumption_flat_i)
    elif rate_scenario == "dsot":
        # Load in necessary data for the DSO+T rate
        trans_fixed_charge = tariff["DSO_" + dso_num]["transactive_connection_charge"]

        # Obtain the DSO expenses (e.g., operational expenditures, capital expenditures)
        dso_expenses = get_total_dso_costs(case_path, dso_num, rate_scenario)

        # Initialize some of the closed-form solution components
        total_consumption_dsot_rc = 0
        rev_DA_energy_charge_dsot_rc = 0
        rev_DA_energy_charge_dsot_i = 0
        rev_RT_energy_charge_dsot_rc = 0
        rev_RT_energy_charge_dsot_i = 0
        rev_fixed_charge_dsot_rc = 0

        # Iterate through each consumer to find certain components
        for each in metadata["billingmeters"]:
            #SA: fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
            #SA: fixed charge is now based on tariff class END
            # Calculate the necessary rate components for residential and commercial 
            # consumers
            if metadata["billingmeters"][each]["tariff_class"] in [
                "residential",
                "commercial",
            ]:
                # Update the total consumption
                total_consumption_dsot_rc += meter_df.loc[(each, "kw-hr"), "sum"]

                # Update the total revenue from fixed charges
                rev_fixed_charge_dsot_rc += trans_fixed_charge * len(months)

                # Update the total revenue from DA energy charges
                rev_DA_energy_charge_dsot_rc += (
                    trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                )

                # Update the total revenue from RT energy charges
                if include_RT:
                    rev_RT_energy_charge_dsot_rc += (
                        trans_df.loc[(each, "RT_cost"), "sum"] * trans_retail_scale
                    )

            elif metadata["billingmeters"][each]["tariff_class"] == "industrial":
                # Update the total revenue from DA energy charges
                rev_DA_energy_charge_dsot_i += (
                    trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                )

                # Update the total revenue from RT energy charges
                if include_RT:
                    rev_RT_energy_charge_dsot_i += (
                        trans_df.loc[(each, "RT_cost"), "sum"] * trans_retail_scale
                    )

        # Calculate the necessary rate components for industrial consumers
        total_consumption_dsot_i = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]
        rev_fixed_charge_dsot_i = trans_fixed_charge * len(months) * num_ind_cust
        da_lmp_stats = (
            pd.read_csv(
                os.path.join(case_path, "Annual_DA_LMP_Load_data.csv"), index_col=0
            )
            / 1000
        )
        indust_df = load_indust_data(industrial_file, range(1, 2)) * 1000
        rev_DA_energy_charge_dsot_i += (
            indust_df.loc[0, "Bus" + dso_num]
            * da_lmp_stats.loc[:, "da_lmp" + dso_num].sum()
        )

        # Find the volumetric price for the DSO+T rate, assuming that each consumer is 
        # taking service under the DSO+T rate
        prices["dsot_volumetric_rate"] = (
            dso_expenses
            - sf
            * (
                rev_DA_energy_charge_dsot_rc
                + rev_RT_energy_charge_dsot_rc
                + rev_fixed_charge_dsot_rc
            )
            - (
                rev_fixed_charge_dsot_i
                + rev_DA_energy_charge_dsot_i
                + rev_RT_energy_charge_dsot_i
                )
        ) / (sf * total_consumption_dsot_rc + total_consumption_dsot_i)

        # Initialize some of the closed-form solution components
        total_consumption_flat_rc = 0
        rev_demand_charge_flat_rc = 0
        rev_fixed_charge_flat_rc = 0
        total_tier_credit_flat_rc = 0
        rev_DA_energy_charge_dsot = 0
        rev_RT_energy_charge_dsot = 0
        rev_volumetric_charge_dsot = 0
        rev_fixed_charge_dsot = 0

        # Iterate through each consumer to allocate costs according to the tariff under 
        # which they take service
        for each in metadata["billingmeters"]:
            #SA: fixed charge is now based on tariff class START
            tariff_class = metadata["billingmeters"][each]["tariff_class"]
            fixed_charge = get_base_connection_charge(tariff, dso_num, tariff_class)
            #SA: fixed charge is now based on tariff class END

            # Calculate the necessary rate components for residential and commercial
            # consumers
            if metadata["billingmeters"][each]["tariff_class"] in [
                "residential",
                "commercial",
            ]:
                if metadata["billingmeters"][each]["cust_participating"]:
                    # Calculate the consumer's market-related charges under the DSO+T 
                    # tariff
                    rev_DA_energy_charge_dsot += (
                        trans_df.loc[(each, "DA_cost"), "sum"] * trans_retail_scale
                    )
                    if include_RT:
                        rev_RT_energy_charge_dsot += (
                            trans_df.loc[(each, "RT_cost"), "sum"] * trans_retail_scale
                        )

                    # Calculate the consumer's volumetric charge under the DSO+T tariff
                    rev_volumetric_charge_dsot += (
                        meter_df.loc[(each, "kw-hr"), "sum"]
                        * prices["dsot_volumetric_rate"]
                    )

                    #Calculate the consumer's fixed charge under the DSO+T tariff
                    rev_fixed_charge_dsot += trans_fixed_charge * len(months)
                else:
                    # Update total consumption for the flat rate consumers
                    total_consumption_flat_rc += meter_df.loc[(each, "kw-hr"), "sum"]

                    # Specify the demand charge based on the consumer's sector type
                    demand_charge = tariff["DSO_" + dso_num][
                        metadata["billingmeters"][each]["tariff_class"]
                    ]["demand_charge"]

                    # Update total revenue from demand charges for the flat rate 
                    # consumers
                    rev_demand_charge_flat_rc += demand_charge * sum(
                        meter_df.loc[(each, "max_kw"), m] for m in months
                    )

                    # Update total revenue from fixed charges for the flat rate 
                    # consumers
                    rev_fixed_charge_flat_rc += fixed_charge * len(months)

                    # Update the total tier credit for the flat rate consumers, if the 
                    # consumer qualifies
                    if metadata["billingmeters"][each]["tariff_class"] in [
                        "residential",
                        "commercial",
                    ]:
                        total_tier_credit_flat_rc += sum(
                            calculate_tier_credit(
                                dso_num,
                                metadata["billingmeters"][each]["tariff_class"],
                                tariff,
                                meter_df.loc[(each, "kw-hr"), m],
                            )
                            for m in months
                        )

        # Calculate the necessary rate components for industrial consumers
        total_consumption_flat_i = energy_sum_df.loc[("industrial", "kw-hr"), "sum"]
        rev_demand_charge_flat_i = tariff["DSO_" + dso_num]["industrial"][
            "demand_charge"
        ] * sum(energy_sum_df.loc[("industrial", "demand_quantity"), m] for m in months)

        #SA: fixed charge is now based on tariff class START
        industrial_fixed_charge = get_base_connection_charge(tariff, dso_num, "industrial")
        rev_fixed_charge_flat_i = industrial_fixed_charge * len(months) * num_ind_cust
        #SA: fixed charge is now based on tariff class END

        total_tier_credit_flat_i = sum(
            calculate_tier_credit(
                dso_num,
                "industrial",
                tariff,
                energy_sum_df.loc[("industrial", "kw-hr"), m],
            )
            for m in months
        )

        # Calculate the total revenue obtained from consumers taking service under the 
        # DSO+T rate
        rev_total_dsot = (
            rev_DA_energy_charge_dsot
            + rev_RT_energy_charge_dsot
            + rev_volumetric_charge_dsot
            + rev_fixed_charge_dsot
        )
            
        # Find the energy price for the flat rate
        prices["flat_rate"] = (
            dso_expenses
            - sf
            * (
                rev_total_dsot
                + rev_demand_charge_flat_rc
                + rev_fixed_charge_flat_rc
                + total_tier_credit_flat_rc
            )
            - rev_demand_charge_flat_i
            - rev_fixed_charge_flat_i
            - total_tier_credit_flat_i
        ) / (sf * total_consumption_flat_rc + total_consumption_flat_i)
    
    # Return the prices dictionary
    return prices, dso_expenses, trans_volumetric_rate_for_sub

def get_total_dso_costs(case_path, dso_num, rate_scenario, seasons_dict=None):
    """Sets the DSO's expenses according to the rate scenario being considered. Uses an
    arbitrarily selected large value (that attempts to still be a similar order of 
    magnitude as the DSO's expected expenses) if the DSO CFS results have not been 
    calculated and stored.
    Args:
        case_path (str): A string specifying the directory path of the case being analyzed.
        dso_num (str):  A string specifying the number of the DSo being considered.
        rate_scenario (str): A str specifying the rate scenario under investigation: flat,
        time-of-use, subscription, or transactive.
        seasons_dict (dict): A dict specifying the seasons being considered and their 
        constituent months. Defaults to None.
    Returns:
        dso_expenses (float/dict): The DSO's total expenses, provided as a float, or the 
        seasonal expenses, provided as a dict.
    """

    # Try to read in the DSO CFS summary data
    try:
        dso_df = pd.read_csv(
            os.path.join(case_path, "DSO_CFS_Summary.csv"), index_col=0
        )
    except FileNotFoundError:
        print(
            "The DSO CFS summary data is not available. Will default to an arbitrarily "
            + "selected large value."
        )
        dso_df = None

    # Assign capital and operating expenses based on the rates being considered
    if rate_scenario == "flat":
        if dso_df is None:
            dso_expenses = 1e10
        else:
            dso_expenses = 1000 * (
                float(dso_df.loc["CapitalExpenses", "DSO_" + dso_num])
                + float(dso_df.loc["OperatingExpenses", "DSO_" + dso_num])
            )
    elif rate_scenario == "time-of-use":
        dso_expenses = {}
        num_seasons = len(seasons_dict)
        for s in seasons_dict:
            if dso_df is None:
                dso_expenses[s] = 1e10 / num_seasons
            else:
                dso_expenses[s] = 1000 * sum(
                    float(dso_df.loc["CapitalExpenses_" + m, "DSO_" + dso_num])
                    + float(dso_df.loc["OperatingExpenses_" + m, "DSO_" + dso_num])
                    for m in seasons_dict[s]
                )
    elif rate_scenario in ["subscription", "options"]:  #SA: options
        # Note that this assumes the subscription price is based on a time-of-use rate
        dso_expenses = {}
        num_seasons = len(seasons_dict)
        for s in seasons_dict:
            if dso_df is None:
                dso_expenses[s] = 1e10 / num_seasons
            else:
                dso_expenses[s] = 1000 * sum(
                    float(dso_df.loc["CapitalExpenses_" + m, "DSO_" + dso_num])
                    + float(dso_df.loc["OperatingExpenses_" + m, "DSO_" + dso_num])
                    for m in seasons_dict[s]
                )
    elif rate_scenario == "transactive":
        if dso_df is None:
            dso_expenses = 1e10
        else:
            dso_expenses = 1000 * (
                float(dso_df.loc["CapitalExpenses", "DSO_" + dso_num])
                + float(dso_df.loc["OperatingExpenses", "DSO_" + dso_num])
            )
    elif rate_scenario == "dsot":
        if dso_df is None:
            dso_expenses = 1e10
        else:
            dso_expenses = 1000 * (
                float(dso_df.loc["CapitalExpenses", "DSO_" + dso_num])
                + float(dso_df.loc["OperatingExpenses", "DSO_" + dso_num])
            )

    # Return the DSO's expenses
    return dso_expenses


# def calc_te_bill(metadata, meter_df, tariff):
    # """ Calculate the customer bill using realtime meter and agent bid data and transactive tariff structure.
    # Args:
    #     metadata (dict): metadata structure for the DSO to be analyzed
    #     meter_df (dataframe): monthly and total energy consumption and peak power by house (meter)
    #     tariff (dict): dictionary of fixed tariff structure
    # Returns:
    #     bill_df : dataframe of monthly and total bill for each house broken out by each element (energy, demand,
    #     connection, and total bill)
    #     """
    # Customer participation:
    # Need to determine if a customer is participating in transactive program or not
    # If not then their bill is calculated using the baseline equations and tariffs (I assume that is not safe to assume
    # that I can just pull the baseline values.  Better to recalculate)
    # Need to recalculate change in flat tariff for fixed customers similiar to baseline case.

    # Need to calculate the DA and Realtime price structure
    # DA price structure is:
    # DAP = A_da + LMP_da / 1000 + DMP_da + D + Delta_D
    # A_da = day ahead multiplier from tariff dictionary
    # LMP_da is the cleared price determined at 10 am as found in the dso_market 86400 file?
    # DMP_da = Retail_rate_da - LMP_da
    # D comes from tariff (needs to be assumed and then calculated to true up revenue).
    # Delta_D = to be determined peanut buttering of DMP_da charges as rebate.  Over year sum of DMP and Delta_D
    # should offset.  Offset should only go to folks on the feeder/substation affected.

    # RT price structure is:
    # RTP = A_rt + LMP_rt / 1000 + DMP_rt + D + Delta_D +Risk
    # A_rt = day ahead multiplier from tariff dictionary
    # LMP_rt is the realtime price as found in the dso_market 300 file?
    # DMP_rt = Retail_rate_da - LMP_da
    # Retail_rate_rt comes from price in the retail_market 300 file??
    # D comes from tariff (needs to be assumed and then calculated to true up revenue).
    # Delta_D = to be determined peanut buttering of DMP_rt charges as rebate to transactive customers.
    #           Over year sum of DMP and Delta_D
    # should offset
    # Risk = ????? average flat risk premium [$/kWh] for customers not making binding bids in day-ahead market.
    #   Will be set in tariff dictionary.  Since it is flat it will not affect agent behavior.

    # Calculation of DA and RT energy consumption at each 5 minute interval:
    # Q_da = sum of each agents day ahead commitment at 10 am.  Where does this come from ???????????
    # ###^^^^^ are these values hourly or 5 minute?
    # Q_rt = Meter_rt - Q_da

    # Calculation of energy bill:
    # for each day (then summing each day per month)
    # RTC =  RTP * Q_rt (product sum for the day)
    # DAC = DAP * Q_da (product sum for the day)
    # Flat_Charge = Q_total * D
    # Connection charge
    # Flat rebate = rebate to all on substation of congestion charge (do rebate retroactively monthly)
    # bill = RTC + DAC + Flat_C + Connection - Rebate
    # bill_2 = bill corrected with new flat rate for all rate payers on DSO to square up revenue with expenses.

    # data structure:
    # Energy:
    # energy bought DA
    # energy bought RT
    # peak power consumption (15 minute) for comparison to baseline
    # bill:
    # DA energy cost
    # DA congestion charge
    # RT energy cost
    # RT congestion charge
    # rebate charge
    # Flat energy charge
    # Connection Charge


def DSO_rate_making(
        case,
        base_case,
        dso_num,
        metadata,
        tariff_path,
        dso_scaling_factor,
        num_indust_cust,
        case_name="",
        rate_scenario=None,
        trans_cost_balance_method=None,
        include_RT=True,
        bl_demand_df_multiplier=1.0,  #SA
        mult_case="time_varying",  #SA
        fixed_charge_factor=0,  #SA
):
    """ Main function to call for calculating the customer energy consumption, monthly bills, and tariff adjustments to
    ensure revenue matches expenses.  Saves meter and bill dataframes to a hdf5 file.
    Args:
        case (str): directory path for the case to be analyzed
        base_case (str): directory path for the base case containing baseline demand values
        dso_num (str): number of the DSO folder to be opened
        metadata:
        tariff_path:
        dso_scaling_factor (float): multiplier on customer bills to reflect the total number of customers in the DSO
        num_indust_cust (int): number of industrial customers
        case_name (str): name of the case ('MR-BAU', 'MR-Batt', 'MR-Flex', 'MR-BAU', 'MR-Batt', 'MR-Flex')
        rate_scenario (str): A str specifying the rate scenario under investigation: flat,
        time-of-use, subscription, or transactive. If None, this function defaults to DSO+T.
        trans_cost_balance_method (str): A str indicating the cost component of the transactive 
        rate that will be adjusted to recover all unmet costs.
    Returns:
        meter_df : dataframe of energy consumption and max 15 minute power consumption for each month and total
        bill_df : dataframe of monthly and total bill for each house broken out by each element (energy, demand,
        connection, and total bill)
        tariff: Updated dictionary of tariff structure with rates adjusted to ensure revenue meets expenses
        surplus: dollar value difference between dso revenue and expenses.  When converged should be tiny (e.g. 1e-12)
        """

    counter_factual = False

    # Specify the Tariff file name for DSO+T-related scenarios
    file_name = 'rate_case_values_' + case_name + '.json'
    
    # Specify the Tariff file name for scenarios related to the rates scenarios project
    if (rate_scenario is not None) and (case_name == ""):
        file_name = "rate_case_values_" + rate_scenario + ".json"

    # Load Tariff structure
    tariff = load_json(tariff_path, file_name, False)

    # ============ SA: Pick fixed charges based on factor ============
    print(f"\n{'=' * 60}")
    print(f"Fixed Charge Factor: {fixed_charge_factor}")
    print(f"{'=' * 60}")

    factor_key = str(fixed_charge_factor)
    _bcc_original = {}  # keep the factor-keyed dicts for later restore
    for cust_class in ["residential", "commercial", "industrial"]:
        bcc = tariff["DSO_" + str(dso_num)][cust_class]["base_connection_charge"]
        _bcc_original[cust_class] = bcc
        if isinstance(bcc, dict):
            if factor_key not in bcc:
                raise KeyError(
                    f"fixed_charge_factor {fixed_charge_factor} (key "
                    f"'{factor_key}') is not present in "
                    f"base_connection_charge for {cust_class} in "
                    f"{file_name}. Available keys: {sorted(bcc)}")
            charge = float(bcc[factor_key])
        else:
            # Already a scalar, so the factor cannot be honored. Warn rather
            # than silently reusing a value from a previous run.
            charge = float(bcc)
            print(f"  WARNING: base_connection_charge for {cust_class} is a "
                  f"scalar; fixed_charge_factor {fixed_charge_factor} is "
                  "being IGNORED.")
        tariff["DSO_" + str(dso_num)][cust_class]["base_connection_charge"] = charge
        print(f"  {cust_class}: ${charge:.2f}/month")
    # ============ SA: END Pick fixed charges based on factor ============

    # Load in transactive A values from simulation settings to ensure consistency
    default_config = load_json(tariff_path, 'default_case_config.json')
    tariff['DSO_'+ str(dso_num)]['transactive_LMP_multiplier'] = default_config['MarketPrep']['DSO']['dso_retail_scaling']

    energy_file = case + '/energy_dso_' + str(dso_num) + '_data.h5'
    trans_file = case + '/transactive_dso_' + str(dso_num) + '_data.h5'
    year_meter_df = pd.read_hdf(energy_file, key='energy_data', mode='r')
    year_energysum_df = pd.read_hdf(energy_file, key='energy_sums', mode='r')
    year_trans_df = pd.read_hdf(trans_file, key='trans_data', mode='r')

    # Specify the file path of the bulk industrial loads
    case_config = load_json(case, "generate_case_config.json")
    industrial_file = os.path.join(tariff_path, case_config["indLoad"][5].split("/")[-1])

    # Check the value of the transactive cost balance method flag
    if trans_cost_balance_method not in [None, "volumetric", "fixed"]:
        raise ValueError(
            f"{trans_cost_balance_method} is not a supported cost balance method "
            + "for the transactive rate. Please try again."
        )

    # Calculate the prices the ensure enough revenue is collected to recover the
    # DSO's expenses in the Rate Scenario analysis
    prices, dso_expenses, trans_volumetric_rate_for_sub = calculate_tariff_prices(
        case,
        base_case,
        metadata,
        year_meter_df,
        year_trans_df,
        year_energysum_df,
        tariff,
        str(dso_num),
        dso_scaling_factor,
        num_indust_cust,
        industrial_file,
        rate_scenario,
        trans_cost_balance_method,
        include_RT,
        bl_demand_df_multiplier=bl_demand_df_multiplier,  #SA
        mult_case=mult_case,  # SA
        fixed_charge_factor=fixed_charge_factor,  #SA: options
    )

    # Update the price datasets accordingly
    if rate_scenario == "flat":
        # Update the variables
        tariff["DSO_" + str(dso_num)]["flat_rate"] = prices["flat_rate"]
    elif rate_scenario == "time-of-use":
        # Update the variables
        tariff["DSO_" + str(dso_num)]["flat_rate"] = prices["flat_rate"]
        # data_path = os.path.expandvars('$TESPDIR/examples/analysis/dsot/data') #SA
        tou_params = load_json(case, "time_of_use_parameters.json", False)
        for m in tou_params["DSO_" + str(dso_num)].keys():
            tou_params["DSO_" + str(dso_num)][m]["price"] = prices[
                "tou_rate_" + tou_params["DSO_" + str(dso_num)][m]["season"]
            ]

        # Store the variables in the appropriate files, if not done later
        with open(os.path.join(case, "time_of_use_parameters.json"), "w") as fp:
            json.dump(tou_params, fp)
    elif rate_scenario == "subscription":
        # Update the variables
        tariff["DSO_" + str(dso_num)]["flat_rate"] = prices["flat_rate"]
        parent_path = os.path.dirname(case)  #SA
        
        tou_params = load_json(parent_path, "time_of_use_parameters.json", False)  #SA
        for m in tou_params["DSO_" + str(dso_num)].keys():
            tou_params["DSO_" + str(dso_num)][m]["price"] = prices[
                "subscription_rate_" + tou_params["DSO_" + str(dso_num)][m]["season"]
            ]
        # Store the variables in the appropriate files, if not done later
        with open(os.path.join(case, "time_of_use_parameters.json"), "w") as fp:
            json.dump(tou_params, fp)
    # SA: options START -- option rates written to the Options case folder only
    elif rate_scenario == "options":
        tariff["DSO_" + str(dso_num)]["flat_rate"] = prices["flat_rate"]
        parent_path = os.path.dirname(case)
        tou_params = load_json(parent_path, "time_of_use_parameters.json", False)
        option_rates = {}
        for m in tou_params["DSO_" + str(dso_num)].keys():
            s = tou_params["DSO_" + str(dso_num)][m]["season"]
            tou_params["DSO_" + str(dso_num)][m]["price"] = prices["option_rate_" + s]
            option_rates[s] = prices["option_rate_" + s]
        tariff["DSO_" + str(dso_num)]["option_rate"] = option_rates
        with open(os.path.join(case, "time_of_use_parameters.json"), "w") as fp:
            json.dump(tou_params, fp)
    # SA: options END
    elif rate_scenario == "transactive":
        # Update the variables
        tariff["DSO_" + str(dso_num)]["flat_rate"] = prices["flat_rate"]
        if trans_cost_balance_method in [None, "volumetric"]:
            tariff["DSO_" + str(dso_num)]["transactive_dist_rate"] = prices[
                "transactive_volumetric_rate"
            ]
        elif trans_cost_balance_method == "fixed":
            tariff["DSO_" + str(dso_num)][
                "transactive_connection_charge"
            ] = prices["transactive_fixed_charge"]
            # tariff["DSO_" + str(dso_num)][
            #     "base_connection_charge"
            # ] = prices["transactive_fixed_charge"]
    elif rate_scenario == "dsot":
        # Update the variables
        tariff["DSO_" + str(dso_num)]["flat_rate"] = prices["flat_rate"]
        tariff["DSO_" + str(dso_num)]["transactive_dist_rate"] = prices[
            "dsot_volumetric_rate"
        ]

    # Calculate consumer bills in the Rate Scenario analysis
    cust_bill_df, billsum_df = calculate_consumer_bills(
        case,
        base_case,
        metadata,
        year_meter_df,
        year_trans_df,
        year_energysum_df,
        tariff,
        str(dso_num),
        dso_scaling_factor,
        num_indust_cust,
        rate_scenario,  # SA: options -- options now bills under its own tariff
        include_RT,
        bl_demand_df_multiplier,  #SA
        mult_case=mult_case,  #SA
        trans_volumetric_rate_for_sub=trans_volumetric_rate_for_sub,  #SA
        option_rates=(tariff["DSO_" + str(dso_num)].get("option_rate")
                      if rate_scenario == "options" else None),  #SA: options
    )

    # Need to save files to hdf5 format.
    bill_file = os.path.join(case, 'bill_dso_' + str(dso_num) + '_data.h5') #SA
    cust_bill_df.to_hdf(bill_file, key='cust_bill_data') #SA
    billsum_df.to_hdf(bill_file, key='bill_sum_data')
    cust_bill_df.to_csv(path_or_buf=os.path.join(case, 'cust_bill_dso_' + str(dso_num) + '_data.csv'))
    billsum_df.to_csv(path_or_buf=os.path.join(case, 'billsum_dso_' + str(dso_num) + '_data.csv'))

    # SA: FIXED CHARGE WRITE BACK START
    # Restore the factor-keyed base_connection_charge dicts before persisting,
    # so the tariff file stays usable for other fixed_charge_factor values.
    # Bills are already computed at this point, so this does not affect results.
    for _c, _v in _bcc_original.items():
        tariff["DSO_" + str(dso_num)][_c]["base_connection_charge"] = _v

    with open(os.path.join(tariff_path, file_name), "w") as out_file:
        json.dump(tariff, out_file, indent=2)
    # SA: FIXED CHARGE WRITE BACK END

    # Initialize the DSO_Revenues_and_Energy_Sales and DSO_Cash_Flows dicts
    DSO_Revenues_and_Energy_Sales = {
        "RetailSales": {
            "FlatSales": {
                "FlatSalesRes": {
                    "FlatEnergySalesRes": billsum_df.loc[("residential", "flat_energy_purchased"), "sum"] / 1000, # MW-hr/year
                    "FlatEnergyChargesRes": billsum_df.loc[("residential", "flat_energy_charge"), "sum"] / 1000, # $k
                    "FlatDemandChargesRes": billsum_df.loc[("residential", "flat_demand_charge"), "sum"] / 1000, # $k
                    "FlatFixedChargesRes": billsum_df.loc[("residential", "flat_fixed_charge"), "sum"] / 1000, # $k
                    "FlatAveragePriceRes": billsum_df.loc[("residential", "flat_average_price"), "sum"], # $/kW-hr
                },
                "FlatSalesComm": {
                    "FlatEnergySalesComm": billsum_df.loc[("commercial", "flat_energy_purchased"), "sum"] / 1000, # MW-hr/year
                    "FlatEnergyChargesComm": billsum_df.loc[("commercial", "flat_energy_charge"), "sum"] / 1000, # $k
                    "FlatDemandChargesComm": billsum_df.loc[("commercial", "flat_demand_charge"), "sum"] / 1000, # $k
                    "FlatFixedChargesComm": billsum_df.loc[("commercial", "flat_fixed_charge"), "sum"] / 1000, # $k
                    "FlatAveragePriceComm": billsum_df.loc[("commercial", "flat_average_price"), "sum"], # $/kW-hr
                },
                "FlatSalesInd": {
                    "FlatEnergySalesInd": billsum_df.loc[("industrial", "flat_energy_purchased"), "sum"] / 1000, # MW-hr/year
                    "FlatEnergyChargesInd": billsum_df.loc[("industrial", "flat_energy_charge"), "sum"] / 1000, # $k
                    "FlatDemandChargesInd": billsum_df.loc[("industrial", "flat_demand_charge"), "sum"] / 1000, # $k
                    "FlatFixedChargesInd": billsum_df.loc[("industrial", "flat_fixed_charge"), "sum"] / 1000, # $k
                    "FlatAveragePriceInd": billsum_df.loc[("industrial", "flat_average_price"), "sum"], # $/kW-hr
                },
            },
        },
        "EnergySold": billsum_df.loc[("total", "flat_energy_purchased"), "sum"] / 1000,  # Energy Sold in MW-hr
        "EnergySoldMonthly": {
            m: billsum_df.loc[("total", "flat_energy_purchased"), m] / 1000
            for m in billsum_df
            if m != "sum"
        }, # Energy Sold in MW-hr
        "RequiredRevenue": billsum_df.loc[("total", "flat_total_charge"), "sum"] / 1000, # Energy charges in $k
        "EffectiveCostRetailEnergy": billsum_df.loc[
            ("total", "flat_total_charge"), "sum"
        ]
        / billsum_df.loc[("total", "flat_energy_purchased"), "sum"],  # $/kW-hr
        "DistLosses": {
            "DistLossesCost": year_energysum_df.loc[("total", "dist_loss_$"), "sum"] / 1000,  # DSO Losses in $k
            "DistLossesEnergy": year_energysum_df.loc[("total", "dist_loss_q"), "sum"] / 1000,  # DSO Losses in MW-hrs
        },
    }
    DSO_Cash_Flows = {
        "Revenues": {
            "RetailSales": {
                "FlatSales": {
                    "FlatEnergyCharges": billsum_df.loc[("total", "flat_energy_charge"), "sum"] / 1000, # $k
                    "FlatDemandCharges": billsum_df.loc[("total", "flat_demand_charge"), "sum"] / 1000, # $k
                    "FlatFixedCharges": billsum_df.loc[("total", "flat_fixed_charge"), "sum"] / 1000, # $k
                },
                "TOUSales": {
                    "TOUEnergyCharges": 0,  # $k
                    "TOUDemandCharges": 0,  # $k
                    "TOUFixedCharges": 0
                },
                "SubscriptionSales": {
                    "SubscriptionEnergyCharges": 0,  # $k
                    "SubscriptionDemandCharges": 0,  # $k
                    "SubscriptionFixedCharges": 0,
                    "SubscriptionNetDeviationCharges": 0
                },
                # SA: options START
                "OptionSales": {
                    "OptionMarketCharges": 0,
                    "OptionPayoffCredits": 0,
                    "OptionFixedCharges": 0
                },
                # SA: options END
                "TransactiveSales": {
                    "TransactiveDAEnergyCharges": 0,  # $k
                    "TransactiveRTEnergyCharges": 0,  # $k
                    "TransactiveFixedCharges": 0,
                    "TransactiveVolumetricCharges": 0
                },
                "DSOTSales": {
                    "DSOTDAEnergyCharges": 0,  # $k
                    "DSOTRTEnergyCharges": 0,  # $k
                    "DSOTFixedCharges": 0,
                    "DSOTVolumetricCharges": 0
                },
            },
        },
    }

    # Assign additional information based on the rate scenario
    if rate_scenario == "time-of-use":
        DSO_Revenues_and_Energy_Sales["RetailSales"]["TOUSales"] = {
            "TOUSalesRes": {
                "TOUEnergySalesRes": billsum_df.loc[("residential", "tou_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "TOUEnergyChargesRes": billsum_df.loc[("residential", "tou_energy_charge"), "sum"] / 1000, # $k
                "TOUDemandChargesRes": billsum_df.loc[("residential", "tou_demand_charge"), "sum"] / 1000, # $k
                "TOUFixedChargesRes": billsum_df.loc[("residential", "tou_fixed_charge"), "sum"] / 1000, # $k
                "TOUAveragePriceRes": billsum_df.loc[("residential", "tou_average_price"), "sum"], # $/kW-hr
            },
            "TOUSalesComm": {
                "TOUEnergySalesComm": billsum_df.loc[("commercial", "tou_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "TOUEnergyChargesComm": billsum_df.loc[("commercial", "tou_energy_charge"), "sum"] / 1000, # $k
                "TOUDemandChargesComm": billsum_df.loc[("commercial", "tou_demand_charge"), "sum"] / 1000, # $k
                "TOUFixedChargesComm": billsum_df.loc[("commercial", "tou_fixed_charge"), "sum"] / 1000, # $k
                "TOUAveragePriceComm": billsum_df.loc[("commercial", "tou_average_price"), "sum"], # $/kW-hr
            },
            "TOUSalesInd": {
                "TOUEnergySalesInd": billsum_df.loc[("industrial", "tou_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "TOUEnergyChargesInd": billsum_df.loc[("industrial", "tou_energy_charge"), "sum"] / 1000, # $k
                "TOUDemandChargesInd": billsum_df.loc[("industrial", "tou_demand_charge"), "sum"] / 1000, # $k
                "TOUFixedChargesInd": billsum_df.loc[("industrial", "tou_fixed_charge"), "sum"] / 1000, # $k
                "TOUAveragePriceInd": billsum_df.loc[("industrial", "tou_average_price"), "sum"], # $/kW-hr
            },
        }
        DSO_Revenues_and_Energy_Sales["EnergySold"] += billsum_df.loc[("total", "tou_energy_purchased"), "sum"] / 1000 # Energy Sold in MW-hr
        for m in billsum_df:
            if m != "sum":
                DSO_Revenues_and_Energy_Sales["EnergySoldMonthly"][m] += billsum_df.loc[("total", "tou_energy_purchased"), m] / 1000
        DSO_Revenues_and_Energy_Sales["RequiredRevenue"] += billsum_df.loc[("total", "tou_total_charge"), "sum"] / 1000 # Energy charges in $k
        DSO_Revenues_and_Energy_Sales["EffectiveCostRetailEnergy"] = (
            billsum_df.loc[("total", "flat_total_charge"), "sum"]
            + billsum_df.loc[("total", "tou_total_charge"), "sum"]
        ) / (
            billsum_df.loc[("total", "flat_energy_purchased"), "sum"]
            + billsum_df.loc[("total", "tou_energy_purchased"), "sum"]
        )
        DSO_Cash_Flows["Revenues"]["RetailSales"]["TOUSales"] = {
            "TOUEnergyCharges": billsum_df.loc[("total", "tou_energy_charge"), "sum"] / 1000, # $k
            "TOUDemandCharges": billsum_df.loc[("total", "tou_demand_charge"), "sum"] / 1000, # $k
            "TOUFixedCharges": billsum_df.loc[("total", "tou_fixed_charge"), "sum"] / 1000, # $k
        }
    elif rate_scenario == "subscription":
        DSO_Revenues_and_Energy_Sales["RetailSales"]["SubscriptionSales"] = {
            "SubscriptionSalesRes": {
                "SubscriptionEnergySalesRes": billsum_df.loc[("residential", "subscription_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "SubscriptionEnergyChargesRes": billsum_df.loc[("residential", "subscription_energy_charge"), "sum"] / 1000, # $k
                "SubscriptionDemandChargesRes": billsum_df.loc[("residential", "subscription_demand_charge"), "sum"] / 1000, # $k
                "SubscriptionFixedChargesRes": billsum_df.loc[("residential", "subscription_fixed_charge"), "sum"] / 1000, # $k
                "SubscriptionNetDeviationChargesRes": billsum_df.loc[("residential", "subscription_net_deviation_charge"), "sum"] / 1000, # $k
                "SubscriptionAveragePriceRes": billsum_df.loc[("residential", "subscription_average_price"), "sum"], # $/kW-hr
            },
            "SubscriptionSalesComm": {
                "SubscriptionEnergySalesComm": billsum_df.loc[("commercial", "subscription_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "SubscriptionEnergyChargesComm": billsum_df.loc[("commercial", "subscription_energy_charge"), "sum"] / 1000, # $k
                "SubscriptionDemandChargesComm": billsum_df.loc[("commercial", "subscription_demand_charge"), "sum"] / 1000, # $k
                "SubscriptionFixedChargesComm": billsum_df.loc[("commercial", "subscription_fixed_charge"), "sum"] / 1000, # $k
                "SubscriptionNetDeviationChargesComm": billsum_df.loc[("commercial", "subscription_net_deviation_charge"), "sum"] / 1000, # $k
                "SubscriptionAveragePriceComm": billsum_df.loc[("commercial", "subscription_average_price"), "sum"], # $/kW-hr
            },
            "SubscriptionSalesInd": {
                "SubscriptionEnergySalesInd": billsum_df.loc[("industrial", "subscription_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "SubscriptionEnergyChargesInd": billsum_df.loc[("industrial", "subscription_energy_charge"), "sum"] / 1000, # $k
                "SubscriptionDemandChargesInd": billsum_df.loc[("industrial", "subscription_demand_charge"), "sum"] / 1000, # $k
                "SubscriptionFixedChargesInd": billsum_df.loc[("industrial", "subscription_fixed_charge"), "sum"] / 1000, # $k
                "SubscriptionNetDeviationChargesInd": billsum_df.loc[("industrial", "subscription_net_deviation_charge"), "sum"] / 1000, # $k
                "SubscriptionAveragePriceInd": billsum_df.loc[("industrial", "subscription_average_price"), "sum"], # $/kW-hr
            },
        }
        DSO_Revenues_and_Energy_Sales["EnergySold"] += billsum_df.loc[("total", "subscription_energy_purchased"), "sum"] / 1000 # Energy Sold in MW-hr
        for m in billsum_df:
            if m != "sum":
                DSO_Revenues_and_Energy_Sales["EnergySoldMonthly"][m] += billsum_df.loc[("total", "subscription_energy_purchased"), m] / 1000
        DSO_Revenues_and_Energy_Sales["RequiredRevenue"] += billsum_df.loc[("total", "subscription_total_charge"), "sum"] / 1000 # Energy charges in $k
        DSO_Revenues_and_Energy_Sales["EffectiveCostRetailEnergy"] = (
            billsum_df.loc[("total", "flat_total_charge"), "sum"]
            + billsum_df.loc[("total", "subscription_total_charge"), "sum"]
        ) / (
            billsum_df.loc[("total", "flat_energy_purchased"), "sum"]
            + billsum_df.loc[("total", "subscription_energy_purchased"), "sum"]
        )
        DSO_Cash_Flows["Revenues"]["RetailSales"]["SubscriptionSales"] = {
            "SubscriptionEnergyCharges": billsum_df.loc[("total", "subscription_energy_charge"), "sum"] / 1000, # $k
            "SubscriptionDemandCharges": billsum_df.loc[("total", "subscription_demand_charge"), "sum"] / 1000, # $k
            "SubscriptionFixedCharges": billsum_df.loc[("total", "subscription_fixed_charge"), "sum"] / 1000, # $k
            "SubscriptionNetDeviationCharges": billsum_df.loc[("total", "subscription_net_deviation_charge"), "sum"] / 1000, # $k
        }

    # SA: options START
    elif rate_scenario == "options":
        DSO_Revenues_and_Energy_Sales["RetailSales"]["OptionSales"] = {
            "OptionSales" + c: {
                "OptionEnergySales" + c: billsum_df.loc[(k, "option_energy_purchased"), "sum"] / 1000,
                "OptionMarketCharges" + c: billsum_df.loc[(k, "option_market_charge"), "sum"] / 1000,
                "OptionPayoffCredits" + c: billsum_df.loc[(k, "option_payoff_credit"), "sum"] / 1000,
                "OptionFixedCharges" + c: billsum_df.loc[(k, "option_fixed_charge"), "sum"] / 1000,
                "OptionAveragePrice" + c: billsum_df.loc[(k, "option_average_price"), "sum"],
            }
            for c, k in [("Res", "residential"), ("Comm", "commercial"),
                         ("Ind", "industrial")]
        }
        DSO_Revenues_and_Energy_Sales["EnergySold"] += \
            billsum_df.loc[("total", "option_energy_purchased"), "sum"] / 1000
        for m in billsum_df:
            if m != "sum":
                DSO_Revenues_and_Energy_Sales["EnergySoldMonthly"][m] += \
                    billsum_df.loc[("total", "option_energy_purchased"), m] / 1000
        DSO_Revenues_and_Energy_Sales["RequiredRevenue"] += \
            billsum_df.loc[("total", "option_total_charge"), "sum"] / 1000
        DSO_Revenues_and_Energy_Sales["EffectiveCostRetailEnergy"] = (
                                                                             billsum_df.loc[
                                                                                 ("total", "flat_total_charge"), "sum"]
                                                                             + billsum_df.loc[
                                                                                 ("total",
                                                                                  "option_total_charge"), "sum"]
                                                                     ) / (
                                                                             billsum_df.loc[("total",
                                                                                             "flat_energy_purchased"), "sum"]
                                                                             + billsum_df.loc[("total",
                                                                                               "option_energy_purchased"), "sum"]
                                                                     )
        DSO_Cash_Flows["Revenues"]["RetailSales"]["OptionSales"] = {
            "OptionMarketCharges": billsum_df.loc[("total", "option_market_charge"), "sum"] / 1000,
            "OptionPayoffCredits": billsum_df.loc[("total", "option_payoff_credit"), "sum"] / 1000,
            "OptionFixedCharges": billsum_df.loc[("total", "option_fixed_charge"), "sum"] / 1000,
        }
    # SA: options END
    elif rate_scenario == "transactive":
        DSO_Revenues_and_Energy_Sales["RetailSales"]["TransactiveSales"] = {
            "TransactiveSalesRes": {
                "TransactiveEnergySalesRes": billsum_df.loc[("residential", "transactive_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "TransactiveDAEnergyChargesRes": billsum_df.loc[("residential", "transactive_DA_energy_charge"), "sum"] / 1000, # $k
                "TransactiveRTEnergyChargesRes": billsum_df.loc[("residential", "transactive_RT_energy_charge"), "sum"] / 1000, # $k
                "TransactiveFixedChargesRes": billsum_df.loc[("residential", "transactive_fixed_charge"), "sum"] / 1000, # $k
                "TransactiveVolumetricChargeRes": billsum_df.loc[("residential", "transactive_volumetric_charge"), "sum"] / 1000, # $k
                "TransactiveAveragePriceRes": billsum_df.loc[("residential", "transactive_average_price"), "sum"], # $/kW-hr
            },
            "TransactiveSalesComm": {
                "TransactiveEnergySalesComm": billsum_df.loc[("commercial", "transactive_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "TransactiveDAEnergyChargesComm": billsum_df.loc[("commercial", "transactive_DA_energy_charge"), "sum"] / 1000, # $k
                "TransactiveRTEnergyChargesComm": billsum_df.loc[("commercial", "transactive_RT_energy_charge"), "sum"] / 1000, # $k
                "TransactiveFixedChargesComm": billsum_df.loc[("commercial", "transactive_fixed_charge"), "sum"] / 1000, # $k
                "TransactiveVolumetricChargeComm": billsum_df.loc[("commercial", "transactive_volumetric_charge"), "sum"] / 1000, # $k
                "TransactiveAveragePriceComm": billsum_df.loc[("commercial", "transactive_average_price"), "sum"], # $/kW-hr
            },
            "TransactiveSalesInd": {
                "TransactiveEnergySalesInd": billsum_df.loc[("industrial", "transactive_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "TransactiveDAEnergyChargesInd": billsum_df.loc[("industrial", "transactive_DA_energy_charge"), "sum"] / 1000, # $k
                "TransactiveRTEnergyChargesInd": billsum_df.loc[("industrial", "transactive_RT_energy_charge"), "sum"] / 1000, # $k
                "TransactiveFixedChargesInd": billsum_df.loc[("industrial", "transactive_fixed_charge"), "sum"] / 1000, # $k
                "TransactiveVolumetricChargeInd": billsum_df.loc[("industrial", "transactive_volumetric_charge"), "sum"] / 1000, # $k
                "TransactiveAveragePriceInd": billsum_df.loc[("industrial", "transactive_average_price"), "sum"], # $/kW-hr
            },
        }
        DSO_Revenues_and_Energy_Sales["EnergySold"] += billsum_df.loc[("total", "transactive_energy_purchased"), "sum"] / 1000 # Energy Sold in MW-hr
        for m in billsum_df:
            if m != "sum":
                DSO_Revenues_and_Energy_Sales["EnergySoldMonthly"][m] += billsum_df.loc[("total", "transactive_energy_purchased"), m] / 1000
        DSO_Revenues_and_Energy_Sales["RequiredRevenue"] += billsum_df.loc[("total", "transactive_total_charge"), "sum"] / 1000 # Energy charges in $k
        DSO_Revenues_and_Energy_Sales["EffectiveCostRetailEnergy"] = (
            billsum_df.loc[("total", "flat_total_charge"), "sum"]
            + billsum_df.loc[("total", "transactive_total_charge"), "sum"]
        ) / (
            billsum_df.loc[("total", "flat_energy_purchased"), "sum"]
            + billsum_df.loc[("total", "transactive_energy_purchased"), "sum"]
        )
        DSO_Cash_Flows["Revenues"]["RetailSales"]["TransactiveSales"] = {
            "TransactiveDAEnergyCharges": billsum_df.loc[("total", "transactive_DA_energy_charge"), "sum"] / 1000, # $k
            "TransactiveRTEnergyCharges": billsum_df.loc[("total", "transactive_RT_energy_charge"), "sum"] / 1000, # $k
            "TransactiveFixedCharges": billsum_df.loc[("total", "transactive_fixed_charge"), "sum"] / 1000, # $k
            "TransactiveVolumetricCharges": billsum_df.loc[("total", "transactive_volumetric_charge"), "sum"] / 1000, # $k
        }
    elif rate_scenario == "dsot":
        DSO_Revenues_and_Energy_Sales["RetailSales"]["DSOTSales"] = {
            "DSOTSalesRes": {
                "DSOTEnergySalesRes": billsum_df.loc[("residential", "dsot_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "DSOTDAEnergyChargesRes": billsum_df.loc[("residential", "dsot_DA_energy_charge"), "sum"] / 1000, # $k
                "DSOTRTEnergyChargesRes": billsum_df.loc[("residential", "dsot_RT_energy_charge"), "sum"] / 1000, # $k
                "DSOTFixedChargesRes": billsum_df.loc[("residential", "dsot_fixed_charge"), "sum"] / 1000, # $k
                "DSOTVolumetricChargeRes": billsum_df.loc[("residential", "dsot_volumetric_charge"), "sum"] / 1000, # $k
                "DSOTAveragePriceRes": billsum_df.loc[("residential", "dsot_average_price"), "sum"], # $/kW-hr
            },
            "DSOTSalesComm": {
                "DSOTEnergySalesComm": billsum_df.loc[("commercial", "dsot_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "DSOTDAEnergyChargesComm": billsum_df.loc[("commercial", "dsot_DA_energy_charge"), "sum"] / 1000, # $k
                "DSOTRTEnergyChargesComm": billsum_df.loc[("commercial", "dsot_RT_energy_charge"), "sum"] / 1000, # $k
                "DSOTFixedChargesComm": billsum_df.loc[("commercial", "dsot_fixed_charge"), "sum"] / 1000, # $k
                "DSOTVolumetricChargeComm": billsum_df.loc[("commercial", "dsot_volumetric_charge"), "sum"] / 1000, # $k
                "DSOTAveragePriceComm": billsum_df.loc[("commercial", "dsot_average_price"), "sum"], # $/kW-hr
            },
            "DSOTSalesInd": {
                "DSOTEnergySalesInd": billsum_df.loc[("industrial", "dsot_energy_purchased"), "sum"] / 1000, # MW-hr/year
                "DSOTDAEnergyChargesInd": billsum_df.loc[("industrial", "dsot_DA_energy_charge"), "sum"] / 1000, # $k
                "DSOTRTEnergyChargesInd": billsum_df.loc[("industrial", "dsot_RT_energy_charge"), "sum"] / 1000, # $k
                "DSOTFixedChargesInd": billsum_df.loc[("industrial", "dsot_fixed_charge"), "sum"] / 1000, # $k
                "DSOTVolumetricChargeInd": billsum_df.loc[("industrial", "dsot_volumetric_charge"), "sum"] / 1000, # $k
                "DSOTAveragePriceInd": billsum_df.loc[("industrial", "dsot_average_price"), "sum"], # $/kW-hr
            },
        }
        DSO_Revenues_and_Energy_Sales["EnergySold"] += billsum_df.loc[("total", "dsot_energy_purchased"), "sum"] / 1000 # Energy Sold in MW-hr
        for m in billsum_df:
            if m != "sum":
                DSO_Revenues_and_Energy_Sales["EnergySoldMonthly"][m] += billsum_df.loc[("total", "dsot_energy_purchased"), m] / 1000
        DSO_Revenues_and_Energy_Sales["RequiredRevenue"] += billsum_df.loc[("total", "dsot_total_charge"), "sum"] / 1000 # Energy charges in $k
        DSO_Revenues_and_Energy_Sales["EffectiveCostRetailEnergy"] = (
            billsum_df.loc[("total", "flat_total_charge"), "sum"]
            + billsum_df.loc[("total", "dsot_total_charge"), "sum"]
        ) / (
            billsum_df.loc[("total", "flat_energy_purchased"), "sum"]
            + billsum_df.loc[("total", "dsot_energy_purchased"), "sum"]
        )
        DSO_Cash_Flows["Revenues"]["RetailSales"]["DSOTSales"] = {
            "DSOTDAEnergyCharges": billsum_df.loc[("total", "dsot_DA_energy_charge"), "sum"] / 1000, # $k
            "DSOTRTEnergyCharges": billsum_df.loc[("total", "dsot_RT_energy_charge"), "sum"] / 1000, # $k
            "DSOTFixedCharges": billsum_df.loc[("total", "dsot_fixed_charge"), "sum"] / 1000, # $k
            "DSOTVolumetricCharges": billsum_df.loc[("total", "dsot_volumetric_charge"), "sum"] / 1000, # $k
        }

    # Calculate any mismatch in revenue versus expenses
    if rate_scenario in ["time-of-use", "subscription", "options"]:  # SA: options
        dso_expenses = sum(dso_expenses.values())

    surplus = (DSO_Revenues_and_Energy_Sales["RequiredRevenue"]*1000 - dso_expenses) / dso_expenses * 100

    return DSO_Cash_Flows, DSO_Revenues_and_Energy_Sales, tariff, surplus

def get_cust_bill(cust, bill_df, bill_metadata, energy_df, rate_scenario):
    """ Populates dictionary of individual customer's annual bill.
    Args:
        cust (str): customer name (meter name from GLD dictionary)
        bill_df (dataframe): dataframe of annual and monthly customer bills
        bill_metadata (dict): dictionary of GLD metadata including tarrif and building type for each meter
        energy_df
        rate_scenario (str): A str specifying the rate scenario under investigation: flat,
        time-of-use, subscription, or transactive. If None, this function defaults to DSO+T.
    Returns:
        customer_annual_bill (dict): dictionary of customers annual energy bill
        """

    # TODO: Generalize this format - e.g. average rate - inclusion of transactive and subscription etc...

    bill_df = bill_df.fillna(0.0)

    customer_annual_bill = {
        'BillsFix': {
            'PurchasesFix': {
                'EnergyFix': bill_df.loc[(cust, 'flat_energy_charge'), 'sum'],
                'DemandCharges': bill_df.loc[(cust, 'flat_demand_charge'), 'sum']
            },
            'ConnChargesFix': bill_df.loc[(cust, 'flat_fixed_charge'), 'sum'],
            'TotalFix': bill_df.loc[(cust, 'flat_total_charge'), 'sum']
        },
        'EnergyQuantity': bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'],
        'MaxLoad': energy_df.loc[(cust, 'max_kw'), 'sum'],
        'LoadFactor': energy_df.loc[(cust, 'load_factor'), 'sum'],
        'BlendedRate': bill_df.loc[(cust, 'flat_average_price'), 'sum'],
        'RateDesign': rate_scenario,
        'CustomerType': {
            'BuildingType': bill_metadata['billingmeters'][cust]['building_type'],
            'TariffClass': bill_metadata['billingmeters'][cust]['tariff_class'],
        },
        'Volatility': bill_df.loc[(cust, 'flat_total_charge'), 'volatility']
    }

    if rate_scenario == "time-of-use":
        customer_annual_bill.update({
            'BillsTOU': {
                'PurchasesTOU': {
                    'EnergyTotal': bill_df.loc[(cust, 'tou_energy_charge'), 'sum'],
                    'EnergyPeak': bill_df.loc[(cust, 'tou_peak_energy_charge'), 'sum'],
                    'EnergyOffPeak': bill_df.loc[(cust, 'tou_off-peak_energy_charge'), 'sum']
                },
                'DemandChargesTOU': bill_df.loc[(cust, 'tou_demand_charge'), 'sum'],
                'ConnChargesTOU': bill_df.loc[(cust, 'tou_fixed_charge'), 'sum'],
                'TotalTOU': bill_df.loc[(cust, 'tou_total_charge'), 'sum'],
            },
            'BlendedRate': (bill_df.loc[(cust, 'flat_average_price'), 'sum'] *
                           bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                           bill_df.loc[(cust, 'tou_average_price'), 'sum'] *
                            bill_df.loc[(cust, 'tou_energy_purchased'), 'sum'])
                            / (bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                              bill_df.loc[(cust, 'tou_energy_purchased'), 'sum']),
            'EnergyQuantity': bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                              bill_df.loc[(cust, 'tou_energy_purchased'), 'sum'],
        'Volatility': bill_df.loc[(cust, 'tou_total_charge'), 'volatility']
                      + bill_df.loc[(cust, 'flat_total_charge'), 'volatility']
        })

    elif rate_scenario == "subscription":
        customer_annual_bill.update({
            'BillsSubscription': {
                'PurchasesSub': {
                    'EnergySub': bill_df.loc[(cust, 'subscription_energy_charge'), 'sum'],
                    'EnergyDeviationSub': bill_df.loc[(cust, 'subscription_net_deviation_charge'), 'sum']
                },
                'DemandChargesSub': bill_df.loc[(cust, 'subscription_demand_charge'), 'sum'],
                'ConnChargesSub': bill_df.loc[(cust, 'subscription_fixed_charge'), 'sum'],
                'TotalSub': bill_df.loc[(cust, 'subscription_total_charge'), 'sum'],
            },
            'BlendedRate': (bill_df.loc[(cust, 'flat_average_price'), 'sum'] *
                           bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                           bill_df.loc[(cust, 'subscription_average_price'), 'sum'] *
                            bill_df.loc[(cust, 'subscription_energy_purchased'), 'sum'])
                            / (bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                              bill_df.loc[(cust, 'subscription_energy_purchased'), 'sum']),
            'EnergyQuantity': bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] + bill_df.loc[
                (cust, 'subscription_energy_purchased'), 'sum'],
            'Volatility': bill_df.loc[(cust, 'subscription_total_charge'), 'volatility']
                          + bill_df.loc[(cust, 'flat_total_charge'), 'volatility']
        })
    # SA: options START
    elif rate_scenario == "options":
        customer_annual_bill.update({
            'BillsOption': {
                'PurchasesOpt': {
                    'EnergyMarketOpt': bill_df.loc[(cust, 'option_market_charge'), 'sum'],
                    'PayoffCreditOpt': bill_df.loc[(cust, 'option_payoff_credit'), 'sum']
                },
                'ConnChargesOpt': bill_df.loc[(cust, 'option_fixed_charge'), 'sum'],
                'TotalOpt': bill_df.loc[(cust, 'option_total_charge'), 'sum'],
            },
            'BlendedRate': (bill_df.loc[(cust, 'flat_average_price'), 'sum'] *
                            bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                            bill_df.loc[(cust, 'option_average_price'), 'sum'] *
                            bill_df.loc[(cust, 'option_energy_purchased'), 'sum'])
                           / (bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                              bill_df.loc[(cust, 'option_energy_purchased'), 'sum'])
            if (bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                bill_df.loc[(cust, 'option_energy_purchased'), 'sum']) else 0.0,
            'EnergyQuantity': bill_df.loc[(cust, 'flat_energy_purchased'), 'sum']
                              + bill_df.loc[(cust, 'option_energy_purchased'), 'sum'],
            'Volatility': bill_df.loc[(cust, 'option_total_charge'), 'volatility']
                          + bill_df.loc[(cust, 'flat_total_charge'), 'volatility']
        })
    # SA: options END
    elif rate_scenario == "transactive":
        customer_annual_bill.update({
            'BillsTransactive': {
                'PurchasesDyn': {
                    'DAEnergy': bill_df.loc[(cust, 'transactive_DA_energy_charge'), 'sum'],
                    'RTEnergy': bill_df.loc[(cust, 'transactive_RT_energy_charge'), 'sum']
                },
                'DistCharges': bill_df.loc[(cust, 'transactive_volumetric_charge'), 'sum'],
                'ConnChargesDyn': bill_df.loc[(cust, 'transactive_fixed_charge'), 'sum'],
                'TotalDyn': bill_df.loc[(cust, 'transactive_total_charge'), 'sum'],
            },
            'BlendedRate': (bill_df.loc[(cust, 'flat_average_price'), 'sum'] *
                           bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                           bill_df.loc[(cust, 'transactive_average_price'), 'sum'] *
                            bill_df.loc[(cust, 'transactive_energy_purchased'), 'sum'])
                            / (bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                              bill_df.loc[(cust, 'transactive_energy_purchased'), 'sum']),
            'EnergyQuantity': bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] + bill_df.loc[
                (cust, 'transactive_energy_purchased'), 'sum'],
            'Volatility': bill_df.loc[(cust, 'transactive_total_charge'), 'volatility']
                          + bill_df.loc[(cust, 'flat_total_charge'), 'volatility']
        })

    elif rate_scenario == "dsot":
        customer_annual_bill.update({
            'BillsTransactive': {
                'PurchasesDyn': {
                    'DAEnergy': bill_df.loc[(cust, 'dsot_DA_energy_charge'), 'sum'],
                    'RTEnergy': bill_df.loc[(cust, 'dsot_RT_energy_charge'), 'sum']
                },
                'DistCharges': bill_df.loc[(cust, 'dsot_volumetric_charge'), 'sum'],
                'ConnChargesDyn': bill_df.loc[(cust, 'dsot_fixed_charge'), 'sum'],
                'TotalDyn': bill_df.loc[(cust, 'dsot_total_charge'), 'sum'],
            },
            'BlendedRate': (bill_df.loc[(cust, 'flat_average_price'), 'sum'] *
                           bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                           bill_df.loc[(cust, 'dsot_average_price'), 'sum'] *
                            bill_df.loc[(cust, 'dsot_energy_purchased'), 'sum'])
                            / (bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] +
                              bill_df.loc[(cust, 'dsot_energy_purchased'), 'sum']),
            'EnergyQuantity': bill_df.loc[(cust, 'flat_energy_purchased'), 'sum'] + bill_df.loc[
                (cust, 'dsot_energy_purchased'), 'sum'],
            'Volatility': bill_df.loc[(cust, 'dsot_total_charge'), 'volatility']
                          + bill_df.loc[(cust, 'flat_total_charge'), 'volatility']
        })

    return customer_annual_bill

    # ----------------------   MAIN  ------------------------

def _testing():
    '''
    Example of creating energy statistics and bills for each customer (GLD meter) and by customer class.
    '''
    # ------------ Selection of DSO Range  ---------------------------------

    dso_range = range(4, 5)
    # ------------ Select folder locations for different cases ---------

    sys.path.insert(0, dirname(dirname(dirname(abspath(__file__)))))

    data_path = 'C:/Users/reev057\PycharmProjects/DSO+T/Data/Simdata/DER2/V1.1-1336-gb74f2d99/lean_8'
    base_case = 'C:/Users/reev057\PycharmProjects/DSO+T/Data/Simdata/DER2/V1.1-1336-gb74f2d99/lean_8'
    agent_prefix = '/DSO_'
    GLD_prefix = '/Substation_'
    tariff_path = 'C:/Users/reev057/PycharmProjects/TESP/src/examples/analysis/dsot/data'
    metadata_path = 'C:/Users/reev057/PycharmProjects/TESP/src/examples/analysis/dsot/data'

    # ------  For each DSO determine the scaling factor and update the metadata
    for dso_num in dso_range:
        # load DSO metadata
        file_name = 'Substation_' + str(dso_num) + '_glm_dict.json'
        agent_prefix = '/DSO_'
        GLD_prefix = '/Substation_'
        metadata = load_json(base_case + agent_prefix + str(dso_num), file_name)

        DSOmetadata = load_json(metadata_path, '8-metadata-lean.json')
        # TODO: This should be done in meta data and read in.
        dso_scaling_factor = DSOmetadata['DSO_' + str(dso_num)]['number_of_customers'] \
                             * DSOmetadata['DSO_' + str(dso_num)]['RCI customer count mix']['residential'] \
                             / DSOmetadata['DSO_' + str(dso_num)]['number_of_gld_homes']

        # Placeholder code to add whether a customer is participating or not.
        # TODO: this should be done in prepare case and read in as part of GLD meter metadata.
        agent_file_name = 'Substation_' + str(dso_num) + '_agent_dict.json'
        agent_metadata = load_json(base_case + agent_prefix + str(dso_num), agent_file_name)

        metadata = customer_meta_data(metadata, agent_metadata, tariff_path)

        # List of month names, data paths, and day ranges to be used for energy bill creation
        # month_def = [
        #             ['Jan', 'C:/Users/reev057/PycharmProjects/DSO+T\Data/Slim2/case_slim_1', 2, 31],
        #             ['Feb', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_2', 2, 30],
        #             ['March', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_3', 2, 31],
        #             ['April', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_4', 2, 31],
        #             ['May', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_5', 2, 31],
        #             ['June', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_6', 2, 30],
        #             ['July', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_7', 2, 31],
        #             ['August', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_8', 2, 7],
        #             ['Sept', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_9', 2, 30],
        #             ['Oct', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_10', 2, 31],
        #             ['Nov', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_11', 2, 30],
        #             ['Dec', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Slim2/case_slim_12', 2, 7]]
        month_def = [['Jan', 'C:/Users/reev057/PycharmProjects/DSO+T/Data/Simdata\DER2/V1.1-1336-gb74f2d99/lean_8', 2, 4]]

        #  -------------- Calculate dataframe of monthly power consumption and peak power demand ---------
        process_meters = True
        if process_meters:

            for i in range(len(month_def)):
                for day_num in range(month_def[i][2], month_def[i][3]):
                    retail_data_df, retail_index_df = load_retail_data(month_def[i][1], agent_prefix, str(dso_num),
                                                                       str(day_num), 'retail_site')
                tic()
                meter_df, energysum_df = read_meters(metadata, month_def[i][1], GLD_prefix, str(dso_num),
                                                     list(range(month_def[i][2], month_def[i][3])), dso_scaling_factor,
                                                     metadata_path)
                print('Meter reading complete: DSO ' + str(dso_num) + ', Month ' + month_def[i][0])
                toc()

        #  -------------- Create dataframe with all monthly energy metrics and create annual sum ---------

        year_meter_df, year_energysum_df, year_trans_sum_df = annual_energy(month_def, GLD_prefix, str(dso_num),
                                                                            metadata)
        os.chdir(data_path)
        year_meter_df.to_hdf('energy_dso_' + str(dso_num) + '_data.h5', key='energy_data')
        year_energysum_df.to_hdf('energy_dso_' + str(dso_num) + '_data.h5', key='energy_sums')
        year_trans_sum_df.to_hdf('transactive_dso_' + str(dso_num) + '_data.h5', key='trans_data')

        required_revenue = 10000000

        DSO_Cash_Flows, DSO_Revenues_and_Energy_Sales, tariff, surplus = DSO_rate_making(data_path, dso_num, metadata,
                                                                                         required_revenue,
                                                                                         tariff_path,
                                                                                         dso_scaling_factor)

        # Example of getting an annual customer bill in dictionary form:
        customer = list(metadata['billingmeters'].keys())[0]
        cust_bill_file = data_path + '/bill_dso_' + str(dso_num) + '_data.h5'
        cust_bills = pd.read_hdf(cust_bill_file, key='cust_bill_data', mode='r')
        cust_energy = pd.read_hdf(data_path + '/energy_dso_' + str(dso_num) + '_data.h5', key='energy_data', mode='r')
        customer_bill = get_cust_bill(customer, cust_bills, metadata, cust_energy)

        print(DSO_Cash_Flows)
        print(DSO_Revenues_and_Energy_Sales)
        print(customer_bill)
        print(surplus)

# Need to read-in scaling factors at DSO level to scale to correct number of buildings.
# Need separate function to calculate the aggregate industrial bill.
# function to calculate transactive bill
# Need function to read in cashflow (balance) sheets
# what are unit testing requirements for this code...
# add function to sum up all energy charges by customer class.
# add blended rate by customer class
# Calculate load factor for each building and compare to ORNL data.
# Calculate energy consumption by class and compare it to DSO meta-data file (both customer counts and energy consumption)

if __name__ == '__main__':
    _testing()