import json
import os
from datetime import datetime
from os.path import isdir
import shutil
import numpy as np
from pathlib import Path

import pandas as pd
import matplotlib.pyplot as plt #SA
import tesp_support.dsot.Wh_Energy_Purchases as ep
import tesp_support.dsot.plots as pt
import tesp_support.dsot.dso_quadratic_curves as qc
import tesp_support.dsot.dso_rate_making as rm
import tesp_support.dsot.dso_helper_functions as hf


''' This script runs key postprocessing functions that warrant execution after every simulation run.  
It has the following elements:

    0. Setup - establish locations and meta data files etc.
    1. Postprocessing that is required per DSO (and can be parallelized)
    2. Postprocessing that is required across all DSOs and is desired for every run
    3. Postprocessing that is needed over the entire year (and will likely need be executed on Constance).
    4. Postprocessing that compares cases (and will likely need to be executed on Constance).
'''


# --------------- Select folder locations for different cases -----------------
'''To run_annual_postprocessing.py, first finish simulating each month for each 
case. Then, move all case folders to datapath. Suggested datapath is to create 
the subfolder: $TESPDIR/examples/analysis/dsot/data/post_processing
Finally, specify the directories of the cases you want to postprocess, adding
each to the case_list below. 
'''

# hayden = False

# if hayden:
#     flat_path = 'C:/Users/reev057/DSOT-DATA/Rates/Flat'
#     DSOT_path = 'C:/Users/reev057/DSOT-DATA/Rates/DSOT'
#     TOU_path = 'C:/Users/reev057/DSOT-DATA/Rates/TOU'
#     transactive_path = 'C:/Users/reev057/DSOT-DATA/Rates/Transactive' # DE+C case: comapre it with mult 0 subscription case (both code formulation and tariff Paramaters, results, in function "calculate_tariff_prices")
#     subscription_path = 'C:/Users/reev057/DSOT-DATA/Rates/Subscription'
#     metadata_path = 'C:/Users/reev057/PycharmProjects/TESP_Public/examples/analysis/dsot/data'
    
# else:
#     # datapath = os.path.expandvars('$TESPDIR/examples/analysis/dsot/data/post_processing')
#     # flat_path = os.path.join(datapath, 'Flat')
#     # DSOT_path = os.path.join(datapath, 'DSOT')
#     # TOU_path = os.path.join(datapath, 'TOU')
#     # transactive_path = os.path.join(datapath, 'rob-don')
#     # subscription_path = os.path.join(datapath, 'sub') # duplicate the 'rob-don' folder and rename to 'sub'
#     # metadata_path = os.path.expandvars('$TESPDIR/examples/analysis/dsot/data')

#     flat_path = 'C:/Rate Ananlysis Work/Sub/Rates_Scenario/flat-rate/post' #SA: flat
#     DSOT_path = 'C:/Users/reev057/DSOT-DATA/Rates/DSOT' #SA: Dynamic DE
#     TOU_path = 'C:/Users/reev057/DSOT-DATA/Rates/TOU' #SA: TOU
#     transactive_path = 'C:/Rate Ananlysis Work/Sub/Rates_Scenario/Transactive/post' # Dynamic DE+C
#     subscription_path = 'C:/Rate Ananlysis Work/Sub/Rates_Scenario/Subscription/post' # block and swing
#     metadata_path = 'C:/Rate Ananlysis Work/Sub/tesp/examples/analysis/dsot/data8/data' #SA: system config, rate designs, etc.
#     options_path = 'C:/Rate Ananlysis Work/Sub/Rates_Scenario/Options/post' #SA1002: options



# SA: PATH Configuration START--------------------------------------------------------------------------
# All locations are derived from this file's own position on disk, so the
# repo can be moved/cloned anywhere without editing paths.
#
#   <PROJECT_ROOT>/                     e.g. C:\Rate Ananlysis Work\Sub
#     tesp/examples/analysis/dsot/code/run_annual_postprocessing.py  <- here
#     tesp/examples/analysis/dsot/data8/data/                        <- metadata
#     Rates_Scenario/<case>/post/                                    <- sim data
# --------------------------------------------------------------------------
SCRIPT_DIR   = Path(__file__).resolve().parent      # .../dsot/code
DSOT_DIR     = SCRIPT_DIR.parent                    # .../analysis/dsot
TESP_DIR     = SCRIPT_DIR.parents[3]                # .../Sub/tesp
PROJECT_ROOT = SCRIPT_DIR.parents[4]                # .../Sub

# Simulation output lives beside the tesp checkout, not inside it.
# Override with an env var if your data sits on another drive.
RATES_ROOT = Path(os.environ.get("RATES_SCENARIO_DIR",
                                 PROJECT_ROOT / "Rates_Scenario"))

# Downstream code does string concatenation (path + '/Qmax.csv'), so keep
# these as str rather than Path objects.
flat_path         = str(RATES_ROOT / "flat-rate"    / "post")   # Flat
DSOT_path         = str(RATES_ROOT / "DSOT"         / "post")   # Dynamic DE
TOU_path          = str(RATES_ROOT / "TOU"          / "post")   # TOU
transactive_path  = str(RATES_ROOT / "Transactive"  / "post")   # Dynamic DE+C
subscription_path = str(RATES_ROOT / "Subscription" / "post")   # block & swing
options_path      = str(RATES_ROOT / "Options"      / "post")   # options

# System config, rate designs, tariff files, DSO population metadata
metadata_path = str(DSOT_DIR / "data8" / "data")

for _label, _p in [("metadata", metadata_path),
                   ("Rates_Scenario root", str(RATES_ROOT))]:
    if not os.path.isdir(_p):
        raise FileNotFoundError(f"{_label} directory not found: {_p}")

# SA: PATH Configuration END--------------------------------------------------------------------------

# ------------------- Select case_path to post process ------------------------
system_case = "8_hi_system_case_config.json"

# Add cases to case list, in order of dependencies, if any
# Note, do not add the base case to the case_list
case_list = []
case_list.append(DSOT_path)
case_list.append(TOU_path)
case_list.append(transactive_path)
case_list.append(subscription_path)

def run_annual_postprocessing(case_list: list, base_case_path: str, demand_case_path : str, run_base: bool, bl_mult: float, input_case_path: str, output_case_path: str, mult_case: str, fixed_charge_factor: float =0): #SA
    """This function loops through the run_annual_postprocessing script to 
    generate the required metrics files for each case being studied, then 
    square up any revenues and expenses and generates final cash flow statements.


    Args:
        case_list (list): a list of the paths to each case that is NOT the base
            case being post processed
        base_case_path (str): the path to the base case folder (Flat)
        demand_case_path (str): the path to the demand case folder (TOU)
        run_base (bool): whether to run the base case first. Set to true for
            first run. Subsequent runs can set to false.

    Raises:
        Exception: _description_
    """

    # Process the base case first
    if run_base == True:
        case_list.insert(0, str(base_case_path))
    else: 
        pass
    # Run each case once to generate required files, once to square up 
    # case_list = np.repeat(case_list, 2)
    
    for case_path in case_list:
        write_case_path = output_case_path #SA

        #  STEP 0 -- Determine which metrics to post-process

        if not os.path.isfile(os.path.join(output_case_path, 'energy_dso_1_data.h5')): #SA
            print('No annual energy files found, running annual_energy...')
            annual_energy = True
        else: 
            annual_energy = False

        if not os.path.isfile(os.path.join(output_case_path, 'amenity_dso_1_data.h5')): #SA
            print('No amenity data found, running annual_amenity...')
            annual_amenity = True
        else:
            annual_amenity = False

        if not os.path.isfile(os.path.join(output_case_path, 'DSO_load_stats.csv')): #SA
            print('No load stats found, running load_stats...')
            load_stats = True
        else:
            load_stats = False

        if not os.path.isfile(os.path.join(output_case_path, 'Annual_DA_LMP_stats.csv')): #SA
            print("No annual LMP stats found, running annual_lmps")
            annual_lmps = True
        else:
            annual_lmps = False

        if not os.path.isfile(os.path.join(output_case_path, 'generator_statistics_AMES.csv')): #SA
            print('No AMES generator stats found, running gen_stats')
            gen_stats = True
        else:
            gen_stats = False

        if not os.path.isfile(os.path.join(output_case_path, 'DSO_quadratic_curves.json')): #SA
            print('No Quadratic Curves found, running train_lmps')
            train_lmps = True
        else:
            train_lmps = True

        if not os.path.isfile(os.path.join(output_case_path, 'DSO1_Market_Purchases.json')): #SA
            print('No Market Purchases found, running wholesale')
            wholesale = True
        else:
            wholesale = False

        if not os.path.isfile(os.path.join(output_case_path, 'DSO1_Cash_Flows.json')): #SA
            retail = True
        else:
            # Keep retail turned on for now to square up revenue with re-run
            retail = True

        if not os.path.isfile(os.path.join(output_case_path, 'Customer_CSF_Summary.csv')): #SA
            customer_cfs = True
        else:
            customer_cfs = True

        if not os.path.isfile(os.path.join(output_case_path, 'DSO_CSF_Summary.csv')): #SA
            dso_cfs = True
        else:
            dso_cfs = True

        # Set True if you want to automatically determine start and end days of 
        # the month (versus manually set them).
        determine_days = False
        
        # First day in the simulation that data to be analyzed. Run-in days 
        # before this are discarded.
        first_data_day = 4  
        # Number of days at the end of the simulation to be discarded
        discard_end_days = 1  

        config_path = str(SCRIPT_DIR) #SA
        case_config = pt.load_json(config_path, system_case)

        renew_forecast_file = metadata_path + "/" + case_config['genForecastHr'][5].split('/')[-1]
        dso_metadata_file = case_config['dsoPopulationFile']
        DSOmetadata = pt.load_json(metadata_path, dso_metadata_file)

        # DSO range for 8 node case.  (for 200 node case we will need to 
        # determine active DSOs from metadata file).
        dso_range = []
        for DSO in DSOmetadata.keys():
            if 'DSO' in DSO:
                if DSOmetadata[DSO]['used']:
                    dso_range.append(int(DSO.split('_')[-1]))

        case_name = ''
        month_def = []
        rate_scenario = None

        # Determine the rate scenario to investigate
        if case_path == flat_path:
            case_name = 'Flat'
            rate_scenario = "flat"
        if case_path == DSOT_path:
            case_name = 'DSOT'
            rate_scenario = "dsot"
        if case_path == TOU_path:
            case_name = 'TOU'
            rate_scenario = "time-of-use"
        if case_path == transactive_path:
            case_name = 'RandD'
            rate_scenario = "transactive"
        if case_path == subscription_path:
            case_name = 'Sub'
            rate_scenario = "subscription"

        if case_path == options_path: #SA: options
            case_name = 'Options'      #SA: options — own tariff file
            rate_scenario = "options"


        print('---------------Postprocessing ' + str(case_name), 'Case ----------------')


        #  Month, path of month data, first day of real data, last day of real data + 1
        if case_path == TOU_path:
            month_def = [
                ['Jan', case_path + '/8_2016_01_pv_bt_fl_ev', 4, 31],
                ['Feb', case_path + '/8_2016_02_pv_bt_fl_ev', 4, 32],
                ['March', case_path + '/8_2016_03_pv_bt_fl_ev', 5, 33],   #Start and end a day later due to sim issues
                ['April', case_path + '/8_2016_04_pv_bt_fl_ev', 6, 35],   #Start and end two days later due to sim issues
                ['May', case_path + '/8_2016_05_pv_bt_fl_ev', 4, 33],
                ['June', case_path + '/8_2016_06_pv_bt_fl_ev', 4, 33],
                ['July', case_path + '/8_2016_07_pv_bt_fl_ev', 4, 33],
                ['August', case_path + '/8_2016_08_pv_bt_fl_ev', 4, 34],
                ['Sept', case_path + '/8_2016_09_pv_bt_fl_ev', 4, 33],
                ['Oct', case_path + '/8_2016_10_pv_bt_fl_ev', 4, 33],
                ['Nov', case_path + '/8_2016_11_pv_bt_fl_ev', 4, 33],
                ['Dec', case_path + '/8_2016_12_pv_bt_fl_ev', 4, 31]
            ]
        else:
            month_def = [
                ['Jan', case_path + '/8_2016_01_pv_bt_fl_ev', 4, 31],
                ['Feb', case_path + '/8_2016_02_pv_bt_fl_ev', 4, 32],
                ['March', case_path + '/8_2016_03_pv_bt_fl_ev', 4, 32],
                ['April', case_path + '/8_2016_04_pv_bt_fl_ev', 4, 33],
                ['May', case_path + '/8_2016_05_pv_bt_fl_ev', 4, 33],
                ['June', case_path + '/8_2016_06_pv_bt_fl_ev', 4, 33],
                ['July', case_path + '/8_2016_07_pv_bt_fl_ev', 4, 33],
                ['August', case_path + '/8_2016_08_pv_bt_fl_ev', 4, 34],
                ['Sept', case_path + '/8_2016_09_pv_bt_fl_ev', 4, 33],
                ['Oct', case_path + '/8_2016_10_pv_bt_fl_ev', 4, 33],
                ['Nov', case_path + '/8_2016_11_pv_bt_fl_ev', 4, 33],
                ['Dec', case_path + '/8_2016_12_pv_bt_fl_ev', 4, 31]
            ]


        # Verify and implement actual number of simulation days.
        total_sim_days = 0
        generate_case_config = ''
        if not os.path.isfile(os.path.join(output_case_path, 'generate_case_config.json')): #SA
                print('Copying generate_case_config.json to annual case folder')
                shutil.copy2(os.path.join(case_path, '8_2016_01_pv_bt_fl_ev/generate_case_config.json'), os.path.join(output_case_path, 'generate_case_config.json')) #SA

        for month in month_def:
            generate_case_config = pt.load_json(month[1], 'generate_case_config.json')
            num_sim_days = (datetime.strptime(generate_case_config['EndTime'], '%Y-%m-%d %H:%M:%S') -
                            datetime.strptime(generate_case_config['StartTime'], '%Y-%m-%d %H:%M:%S')).days

            # Start at day 'n' after first few days are discarded.  
            # Assumes that simulation runs to end of month with 'm' extra days at the end.
            if determine_days:
                month[2] = first_data_day
                month[3] = num_sim_days - discard_end_days + 1
            month.append(generate_case_config['StartTime'])
            month.append(generate_case_config['EndTime'])
            total_sim_days += month[3] - month[2]

        total_day_range = range(1, total_sim_days + 1)
        metadata_file = case_config['dsoPopulationFile']
        dso_meta_file = metadata_path + '/' + metadata_file
        agent_prefix = '/DSO_'
        GLD_prefix = '/Substation_'

        # Check if there is a plots folder - create if not.
        check_folder = isdir(output_case_path + '/plots') #SA
        if not check_folder:
            os.makedirs(output_case_path + '/plots') #SA

        # STEP 3 -- ANNUAL AGGREGATION AND ANALYSIS FUNCTIONS ------------------
        # (to be run once all month aggregation is complete)

        # --------------- AGGREGATE ANNUAL ENERGY SUMMARIES  -------------------
        for dso_num in dso_range:
            file_name = 'Substation_' + str(dso_num) + '_glm_dict.json'
            GLD_metadata = pt.load_json(month_def[0][1] + agent_prefix + str(dso_num), file_name)
            if annual_energy:
                pt.tic()
                year_meter_df, year_energysum_df, year_trans_sum_df = \
                    rm.annual_energy(month_def, GLD_prefix, str(dso_num), GLD_metadata)
                os.chdir(write_case_path) #SA
                year_meter_df.to_hdf(os.path.join(write_case_path,'energy_dso_' + str(dso_num) + '_data.h5'), key='energy_data')#SA
                year_energysum_df.to_hdf(os.path.join(write_case_path, 'energy_dso_' + str(dso_num) + '_data.h5'), key='energy_sums')#SA
                year_trans_sum_df.to_hdf(os.path.join(write_case_path, 'transactive_dso_' + str(dso_num) + '_data.h5'), key='trans_data')#SA
                print('Annual Customer Energy billing aggregation complete: DSO ' + str(dso_num))
                pt.toc()

            # --------------- AGGREGATE ANNUAL AMENITY SCORES  -----------------
            if annual_amenity:
                annual_amenity_df = pt.annual_amenity(GLD_metadata, month_def, GLD_prefix, str(dso_num))
                os.chdir(write_case_path) #SA
                pt.tic()
                annual_amenity_df.to_hdf(os.path.join(write_case_path, 'amenity_dso_' + str(dso_num) + '_data.h5'), key='amenity_data') #SA
                annual_amenity_df.to_csv(path_or_buf=os.path.join(write_case_path, 'amenity_dso_' + str(dso_num) + '_data.csv'))#SA
                print('Annual Customer amenity impact aggregation complete: DSO ' + str(dso_num))
                pt.toc()

        # --------------- AGGREGATE ANNUAL DSO LOADS and FIND QMAX  ------------
        if load_stats:  # Finds Q_max amongst other things.
            pt.dso_load_stats(dso_range, month_def, output_case_path, metadata_path, True) #SA

        # --------- AGGREGATE ANNUAL LMPS LOADS for FORECASTER RETUNING  -------
        if annual_lmps:
            for dso_num in dso_range:
                pt.dso_lmp_stats(month_def, output_case_path, renew_forecast_file, dso_range) #SA

                # Plot comparison of simulation wholesale prices to actual market data
                # pt.plot_lmp_stats(case_path, case_path, dso_num, 7)

        if gen_stats:
            # Annual LMP needs to be run once to ensure that the annual opf file is created
            # TODO: Check if this means a separate run is needed for gen_stats
            # before metrics flags that follow it.
            GenAMES_df = pt.generation_statistics(output_case_path, config_path, system_case, total_day_range, False) #SA

        if train_lmps:
            obj = qc.DSO_LMPs_vs_Q(output_case_path) #SA
            obj.multiple_fit_calls()
            obj.make_json_out()

            # TODO: Need better workflow to write output coefficients to specific DSO coefficient file of case(s) in question.

        # --------------- DETERMINE WHOLESALE PURCHASES  -----------------------
        # dso_num = '1'
        if wholesale:
            for dso_num in dso_range:
                qmax_df = pd.read_csv(output_case_path + '/Qmax.csv', index_col=[0]) #SA
                time_of_system_peak = datetime.fromisoformat(qmax_df.loc['DSO_Total', 'Time of Peak'])
                Market_Purchases = ep.Wh_Energy_Purchases(output_case_path, str(dso_num), True) #SA
                print(Market_Purchases)
                os.chdir(output_case_path) #SA
                with open('DSO' + str(dso_num) + '_Market_Purchases.json', 'w') as f:
                    json.dump(Market_Purchases, f, indent=2)

        # TODO: Make month usage consistent 'Mar' versus 'March'
        # --------------- DETERMINE RETAIL BILLING  ----------------------------
        # Run Customer billing code to determine revenues
        # Run DSO cash flow to determine total DSO expense = total DSO required revenue.
        # Run Customer billing code to determine revenues and iterate tariffs to match expenses
        # Run final DSO cash flow with final customer revenues.
        #  TODO: break DSO CFS into two parts and execute first part here to have required revenue ready.

        dso_range = [1] #SA: for testing DSO 1

        if retail:
            dso_df = None
            for dso_num in dso_range:
                pt.tic()
                file_name = 'Substation_' + str(dso_num) + '_glm_dict.json'
                GLD_metadata = pt.load_json(month_def[0][1] + agent_prefix + str(dso_num), file_name)

                DSOmetadata = pt.load_json(metadata_path, metadata_file)
                commdata = pt.load_json(metadata_path, 'DSOT_commercial_metadata.json')
                commbldglist = []
                for bldg in commdata['building_model_specifics']:
                    commbldglist.append(bldg)
                residbldglist = ['SINGLE_FAMILY', 'MOBILE_HOME', 'APARTMENTS', 'MULTI_FAMILY']

                for each in GLD_metadata['billingmeters']:
                    GLD_metadata['billingmeters'][each]['tariff_class'] = None
                    for bldg in commbldglist:
                        if bldg in GLD_metadata['billingmeters'][each]['building_type']:
                            GLD_metadata['billingmeters'][each]['tariff_class'] = 'commercial'
                    for bldg in residbldglist:
                        if bldg in GLD_metadata['billingmeters'][each]['building_type']:
                            GLD_metadata['billingmeters'][each]['tariff_class'] = 'residential'
                    if GLD_metadata['billingmeters'][each]['building_type'] == 'UNKNOWN':
                        GLD_metadata['billingmeters'][each]['tariff_class'] = 'industrial'
                    if GLD_metadata['billingmeters'][each]['tariff_class'] is None:
                        raise Exception('Tariff class was not successfully determined for meter ' + each)

                # Placeholder code to add whether a customer is participating or not.
                # TODO: this should be done in prepare case and read in as part of GLD meter metadata.
                agent_file_name = 'Substation_' + str(dso_num) + '_agent_dict.json'
                agent_metadata = pt.load_json(month_def[0][1] + agent_prefix + str(dso_num), agent_file_name)

                GLD_metadata = pt.customer_meta_data(GLD_metadata, agent_metadata, metadata_path)
                num_ind_cust = (DSOmetadata['DSO_' + str(dso_num)]['number_of_customers'] *
                                DSOmetadata['DSO_' + str(dso_num)]['RCI customer count mix']['industrial'])
                dso_scaling_factor = DSOmetadata['DSO_' + str(dso_num)]['scaling_factor']

                trans_cost_balance_method = None
                include_RT = False   # Do (or do not) include RT cost correction component in customer billing.

                print("START multiplier:", bl_mult) #SA
                print("write_case_path:", write_case_path)#SA
                print("Before writing HDF")#SA
                print("Before DSO_rate_making")#SA

                DSO_Cash_Flows, DSO_Revenues_and_Energy_Sales, tariff, surplus_err = rm.DSO_rate_making(
                    output_case_path, #SA
                    demand_case_path,
                    dso_num,
                    GLD_metadata,
                    metadata_path,
                    dso_scaling_factor,
                    num_ind_cust,
                    case_name,
                    rate_scenario,
                    trans_cost_balance_method,
                    include_RT,
                    bl_demand_df_multiplier = bl_mult, #SA
                    mult_case = mult_case, #SA
                    fixed_charge_factor=fixed_charge_factor, #SA
                )

                # Example of getting an annual customer bill in dictionary form:
                customer = list(GLD_metadata['billingmeters'].keys())[0]
                cust_bill_file = output_case_path + '/bill_dso_' + str(dso_num) + '_data.h5' #SA
                cust_bills = pd.read_hdf(cust_bill_file, key='cust_bill_data', mode='r')
                cust_energy = pd.read_hdf(output_case_path + '/energy_dso_' + str(dso_num) + '_data.h5', key='energy_data', mode='r') #SA
                # customer_bill = rm.get_cust_bill(customer, cust_bills, GLD_metadata, cust_energy, rate_scenario)
                customer_bill = rm.get_cust_bill(customer,cust_bills,GLD_metadata,cust_energy,rate_scenario) #SA:Options
                print(customer_bill)

                print("DSO " + str(dso_num) + ": Surplus error = " + str(surplus_err) + "%")
                pt.toc()

                os.chdir(output_case_path) #SA
                with open('DSO' + str(dso_num) + '_Cash_Flows.json', 'w') as f:
                    json.dump(DSO_Cash_Flows, f, indent=2)
                with open('DSO' + str(dso_num) + '_Revenues_and_Energy_Sales.json', 'w') as f:
                    json.dump(DSO_Revenues_and_Energy_Sales, f, indent=2)
                with open('DSO' + str(dso_num) + '_Customer_' + customer + '_Bill.json', 'w') as f:
                    json.dump(customer_bill, f, indent=2)
                with open('DSO' + str(dso_num) + '_Customer_Metadata.json', 'w') as f:
                    json.dump(GLD_metadata, f, indent=2)

        # --------------- DETERMINE CASHFLOW STATEMENTS  -----------------------
        # Run final DSO cash flow with final customer revenues.

        
        if customer_cfs:
            dso_range = [1]
            create_customer_df = True
            if create_customer_df:
                customer_df = hf.get_customer_df(dso_range, output_case_path, metadata_path,rate_scenario, bl_demand_df_multiplier=bl_mult) #SA
                customer_df.to_hdf(output_case_path + '/Master_Customer_Dataframe.h5', key='customer_data') #SA
                customer_df.to_csv(path_or_buf=output_case_path + '/Master_Customer_Dataframe.csv') #SA
            else:
                customer_df = pd.read_hdf(output_case_path + '/Master_Customer_Dataframe.h5', key='customer_data', mode='r') #SA

            main_variables = ['dso', 'tariff_class', 'building_type', 'cust_participating', 'cooling', 'heating', 'income_level']
            variables_combs = [['tariff_class', 'cust_participating'],
                            ['tariff_class', 'cust_participating', 'cooling', 'heating'],
                            ['building_type', 'cust_participating'],
                            # ['tariff_class', 'pv_participating'],
                            # ['tariff_class', 'ev_participating']
                            ['tariff_class', 'cust_participating', 'pv_participating'],
                            ['tariff_class', 'cust_participating', 'ev_participating']
            ]

            customer_mean_df = hf.get_mean_for_diff_groups(customer_df, main_variables, variables_combs, cfs_start_position=25)
            customer_mean_df.to_csv(path_or_buf=output_case_path + '/Customer_CFS_Summary.csv') #SA

        if dso_cfs:
            (
                DSO_df,
                CapitalCosts_dict_list,
                Expenses_dict_list,
                Revenues_dict_list,
                DSO_Cash_Flows_dict_list,
            ) = hf.get_DSO_df(
                dso_range,
                generate_case_config,
                DSOmetadata,
                output_case_path, #SA
                base_case_path, #SA
                rate_scenario, #SA:options
            )

            DSO_df.to_csv(path_or_buf=output_case_path + '/DSO_CFS_Summary.csv') #SA

            os.chdir(output_case_path) #SA
            i = 0
            for dso_num in dso_range:
                with open('DSO' + str(dso_num) + '_Capital_Costs.json', 'w') as f:
                    json.dump(CapitalCosts_dict_list[i], f, indent=2)
                with open('DSO' + str(dso_num) + '_Expenses.json', 'w') as f:
                    json.dump(Expenses_dict_list[i], f, indent=2)
                i += 1

        # 5. Automated calculation of valuation work-flow:
        #       c. Rerun annual customer billing to square up revenue

        # STEP 4 -- COMPARISON BETWEEN CASES OF ANNUAL RESULTS -----------------
        # (to be run once all cases complete)
        # TODO: Comparison analysis to be completed:
        # 1. Slider settings plots
        stats = True
        if stats:
            bill = True
            rci_df = pt.RCI_analysis(dso_range, month_def[0][1], output_case_path, metadata_path, dso_metadata_file, bill) #SA
            params = [
                # ['houses', 'SINGLE_FAMILY', 'cooling_COP'],
                ['billingmeters', 'commercial', 'sqft'],
                ['billingmeters', 'residential', 'sqft'],
                ['billingmeters', 'residential', 'kw-hr'],
                ['billingmeters', 'residential', 'max_kw'],
                ['billingmeters', 'residential', 'avg_load'],
                ['billingmeters', 'residential', 'load_factor'],
                ['billingmeters', 'commercial', 'kw-hr'],
                ['billingmeters', 'commercial', 'max_kw'],
                ['billingmeters', 'commercial', 'avg_load'],
                ['billingmeters', 'commercial', 'load_factor']
            ]

            for para in params:
                pt.metadata_dist_plots(system=para[0], sys_class=para[1], variable=para[2], dso_range=dso_range,
                                    case=month_def[0][1], data_path=output_case_path, metadata_path=metadata_path, #SA
                                    agent_prefix=agent_prefix)

def batch_process():
    base_case_path = flat_path
    demand_case_path = flat_path
    run_base = True
    run_annual_postprocessing(case_list, base_case_path, demand_case_path, run_base)

#SA: This function calculates the fixed charges for all factors and stores them
# in a tariff JSON. The formula used is:
# charge = transactive_fixed_charge + (factor * energy_sales * transactive_rate)
#          / (12 * num_customers)
def calculate_and_store_fixed_charges(metadata_path, factors, tariff_file_name):
    """
    Calculate fixed charges for all factors and store in JSON once.
    Formula: charge = transactive_fixed_charge + (factor*energy_sales*transactive_rate)/(12*num_customers)

    tariff_file_name must be the file DSO_rate_making will actually read, i.e.
    'rate_case_values_' + case_name + '.json'. Writing to any other file leaves
    base_connection_charge as a scalar in the file that is read, and
    fixed_charge_factor is then silently ignored.
    """

    transactive_fixed_charge = 10.0  # Base fixed charge in $/month

    # Data from table
    data = {
        "residential": {
            "total_customers": 893 * 3816.79,
            "transactive_rate": 0.046448735,
            "energy_sales": 40904069954,
        },
        "commercial": {
            "total_customers": 50 * 3816.79,
            "transactive_rate": 0.046448735,
            "energy_sales": 33392951208,
        },
        "industrial": {
            "total_customers": 1 * 41125,
            "transactive_rate": 0.046448735,
            "energy_sales": 19_205_124_825,
        },
    }

    # Factors to test
    factor_list = factors

    # Load tariff
    tariff = pt.load_json(metadata_path, tariff_file_name, False)

    # Create base_connection_charge dict for each customer class
    for cust_class in ["residential", "commercial", "industrial"]:
        tariff["DSO_1"][cust_class]["base_connection_charge"] = {}

        for factor in factor_list:
            num_cust = data[cust_class]["total_customers"]
            energy = data[cust_class]["energy_sales"]
            rate = data[cust_class]["transactive_rate"]

            charge = transactive_fixed_charge + (factor * energy * rate) / (12 * num_cust)
            tariff["DSO_1"][cust_class]["base_connection_charge"][str(factor)] = charge

    # Write to JSON
    tariff_file = os.path.join(metadata_path, tariff_file_name)
    with open(tariff_file, 'w') as f:
        json.dump(tariff, f, indent=2)

    # Print summary
    print("\n" + "="*80)
    print("FIXED CHARGES STORED IN JSON")
    print("="*80)
    print(f"File: {tariff_file}\n")

    print(f"{'Factor':<15}", end="")
    for cust_class in ["residential", "commercial", "industrial"]:
        print(f"{cust_class:<20}", end="")
    print()
    print("-" * 80)

    for factor in factor_list:
        print(f"{factor:<15}", end="")
        for cust_class in ["residential", "commercial", "industrial"]:
            charge = tariff["DSO_1"][cust_class]["base_connection_charge"][str(factor)]
            print(f"${charge:<19.2f}", end="")
        print()

    print("="*80 + "\n")

    return factor_list

#SA: Fixed Factor Dict End


# SA: Must match the case_name assignment inside run_annual_postprocessing,
# because DSO_rate_making builds its tariff filename as
# 'rate_case_values_' + case_name + '.json'. If these drift, the fixed charges
# are written to one file and read from another.
CASE_NAME_MAP = {
    "flat": "Flat",
    "dsot": "DSOT",
    "tou": "TOU",
    "transactive": "RandD",
    "subscription": "Sub",
    "options": "Options",
}


def _case_name_for(case):
    """Resolve the case_name that run_annual_postprocessing will assign."""
    for path, name in [
        (flat_path, "Flat"),
        (DSOT_path, "DSOT"),
        (TOU_path, "TOU"),
        (transactive_path, "RandD"),
        (subscription_path, "Sub"),
        (options_path, "Options"),
    ]:
        if case == path:
            return name
    raise ValueError(
        f"No case_name is defined for '{case}'. Add it here and to the "
        "case_name block in run_annual_postprocessing.")


def one_process():
    case = options_path  # flat_path, subscription_path, options_path, transactive_path
    base_case_path = flat_path
    demand_case_path = flat_path
    run_base = False

    # bl_mult_list = [0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2] #[0.4, 0.8, 1.0]
    bl_mult_list = [0.4]  #
    mult_case_list = ["yearly_tariff_class"]  #
    # mult_case_list = ["yearly_tariff_class", "time_varying", "monthly_tariff_class", "seasonal_tariff_class", "yearly_tariff_class", "monthly_tariff_class_building_type", "seasonal_tariff_class_building_type", "yearly_tariff_class_building_type"]
    fixed_charge_factor_list = [0, 0.1,0.2, 0.3,0.4, 0.5, 0.6,0.7,0.8,0.9,1.0] #[0, 0.5, 1.0]
    # fixed_charge_factor_list = [0]

    # SA: The tariff file DSO_rate_making will read for this case. The fixed
    # charges must be written to this same file.
    case_name = _case_name_for(case)
    tariff_file_name = f"rate_case_values_{case_name}.json"
    tariff_file = os.path.join(metadata_path, tariff_file_name)

    # SA: Each scenario needs its own tariff file. DSO_rate_making writes
    # flat_rate (and, for options, option_rate) back into the file it read, so
    # sharing one file would let one scenario overwrite another's rates. Seed a
    # missing file from the subscription tariff, which has the required
    # structure.
    if not os.path.isfile(tariff_file):
        seed = os.path.join(metadata_path, "rate_case_values_Sub.json")
        if not os.path.isfile(seed):
            raise FileNotFoundError(
                f"Cannot seed {tariff_file_name}: the reference file "
                f"{seed} does not exist.")
        shutil.copy2(seed, tariff_file)
        print(f"Seeded {tariff_file_name} from rate_case_values_Sub.json")

    # SA: The helper rewrites every factor key in one pass, so it only needs to
    # run once per tariff file rather than once per scenario.
    calculate_and_store_fixed_charges(
        metadata_path, fixed_charge_factor_list, tariff_file_name)

    # Only subscription and options depend on the baseline multiplier and the
    # baseline variant. Every other scenario sweeps the fixed charge only.
    baseline_dependent = case in [subscription_path, options_path]
    if baseline_dependent:
        combos = [(b, m) for m in mult_case_list for b in bl_mult_list]
    else:
        combos = [(1.0, "time_varying")]  # placeholders, unused downstream

    total = len(combos) * len(fixed_charge_factor_list)
    succeeded, failures = [], []
    n_done = 0

    print(f"\n{'='*80}")
    print(f"Case: {case_name}   ({case})")
    print(f"Tariff file: {tariff_file}")
    print(f"Scenarios to run: {total}")
    print(f"{'='*80}")

    for bl_mult, mult_case in combos:
        for factor in fixed_charge_factor_list:
            plt.close('all')
            n_done += 1

            if baseline_dependent:
                folder = f"mult{bl_mult}_{mult_case}_fixed{factor}"
            else:
                folder = f"fixed{factor}"

            output_case_path = os.path.join(case, folder)
            os.makedirs(output_case_path, exist_ok=True)

            print(f"\n{'='*80}")
            print(f"[{n_done}/{total}] Running: {output_case_path}")
            if baseline_dependent:
                print(f"  mult={bl_mult}, mult_case={mult_case}, "
                      f"fixed_charge_factor={factor}")
            else:
                print(f"  fixed_charge_factor={factor}")
            print(f"{'='*80}\n")

            # An options run consumes the subscription rate design. Check for
            # it up front so a missing artifact fails immediately instead of
            # after all the upstream metrics have been recomputed.
            if case == options_path:
                rel = Path(output_case_path).relative_to(options_path)
                needed = str(Path(subscription_path) / rel /
                             "DSO_1_subscription_rate_design.json")
                if not os.path.isfile(needed):
                    print(f"SKIP [{folder}]: subscription rate design not "
                          f"found\n  {needed}\n  Run the subscription case "
                          f"for '{folder}' first.")
                    failures.append(
                        (folder, "missing subscription rate design"))
                    continue

                # SA: The strike comes from the subscription design while the
                # fixed charges come from this run's tariff file. Verify the
                # design was built at the same fixed_charge_factor, otherwise
                # the two halves of the tariff are inconsistent.
                try:
                    with open(needed, "r") as fp:
                        _design = json.load(fp)
                    _dfcf = _design.get("fixed_charge_factor")
                    if _dfcf is None:
                        print(f"  WARNING: {os.path.basename(needed)} predates "
                              "fixed_charge_factor recording; cannot verify "
                              f"it matches {factor}.")
                    elif str(_dfcf) != str(factor):
                        print(f"SKIP [{folder}]: the subscription design was "
                              f"built with fixed_charge_factor '{_dfcf}' but "
                              f"this run uses '{factor}'.")
                        failures.append(
                            (folder,
                             f"fixed_charge_factor mismatch: design "
                             f"{_dfcf} vs run {factor}"))
                        continue
                except (OSError, ValueError) as e:
                    print(f"SKIP [{folder}]: cannot read the subscription "
                          f"design: {e}")
                    failures.append((folder, f"unreadable design: {e}"))
                    continue

            try:
                run_annual_postprocessing(
                    case_list=[case],
                    base_case_path=flat_path,
                    demand_case_path=flat_path,
                    run_base=run_base,
                    bl_mult=bl_mult,
                    input_case_path=case,
                    output_case_path=output_case_path,
                    mult_case=mult_case,
                    fixed_charge_factor=factor,
                )
                succeeded.append(folder)
            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"ERROR [{folder}]: {e}")
                failures.append((folder, f"{type(e).__name__}: {e}"))

    print(f"\n{'='*80}")
    if failures:
        print(f"{len(failures)} of {total} scenario(s) FAILED "
              f"({len(succeeded)} succeeded)")
        for folder, err in failures:
            print(f"   FAIL  {folder}: {err.splitlines()[0]}")
        for folder in succeeded:
            print(f"   OK    {folder}")
    else:
        print(f"All {total} scenario(s) completed successfully.")
        for folder in succeeded:
            print(f"   OK    {folder}")
    print(f"{'='*80}")

if __name__ == "__main__":
    # batch_process()
    one_process()