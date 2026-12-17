import requests
import pandas as pd
from pprint import pprint, pformat
from flatten_dict import flatten
from time import sleep
import json
from pyrfc3339 import generate
from datetime import datetime, timezone, timedelta
from dateutil import parser
import pytz 
from retry import retry
import os


class OandaClient():
    def __init__(self, instrument='NAS100_USD', account_id='000-000-0000000000-000', bot_id=''):   
        self.side = 'practice'    # or 'trade'
        self.api_token = 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'
        self.account_id = account_id   
        self.account_currency = 'USD'
        self.instrument = instrument
        self.bot_id = bot_id
        self.telegram_token = 'xxxxxxxxxx:xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'    
        self.chat_id = '000000000000000'

    @retry(tries=3, delay=1)
    def available_instruments(self, get_spreads=False, as_percentage=False):

        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/instruments'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        response = requests.get(url, headers=headers)
        data = response.json()
        
        metals = [(instrument['name'], instrument['displayName']) for instrument in data['instruments'] if instrument['type'] == 'METAL' and instrument['name'][-3:] == self.account_currency]
        cfds = [(instrument['name'], instrument['displayName']) for instrument in data['instruments'] if instrument['type'] == 'CFD'and instrument['name'][-3:] == self.account_currency]
        currencies = [(instrument['name'], instrument['displayName']) for instrument in data['instruments'] if instrument['type'] == 'CURRENCY' and instrument['name'][-3:] == self.account_currency]

        if get_spreads == False:

            return metals, cfds, currencies

        else:
            spreads = []
            for symbol in [instrument[0] for instrument in metals + cfds + currencies]:
                spread = self.get_spread(other_instrument=symbol, as_percentage=as_percentage)
                spreads.append(spread)
                sleep(0.1)

            data = [(a,*b) for a,b in zip(spreads, metals + cfds + currencies)]
            data.sort()

            return data


    @retry(tries=3, delay=1)
    def get_pip_size(self):

        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/instruments?instruments={self.instrument}'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        response = requests.get(url, headers=headers)
        data = response.json()['instruments'][0]['pipLocation']

        return 10**data


    @retry(tries=3, delay=1)
    def get_candles(self, count=144, price='M', granularity='M30', resample_to='2h', regular_hours_only=True, start_of_day='9h30min'):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/instruments/{self.instrument}/candles'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        params = {'count':count,
                  'price':price,
                  'granularity':granularity}

        response = requests.get(url, headers=headers, params=params)
        candles = response.json()['candles']

        rows = []
        for data in candles:
            flat = flatten(data)
            rows.append(flat)

        df = pd.DataFrame(rows)
        df.columns = [str(name) for name in df.columns]
        df = df.rename(columns={"('complete',)":'finished', 
                                "('volume',)":'vol', 
                                "('time',)":'time', 
                                "('mid', 'o')":'open', 
                                "('mid', 'h')":'high', 
                                "('mid', 'l')":'low', 
                                "('mid', 'c')":'close'})

        df['start_time'] = pd.to_datetime(df['time'])
        df = df.set_index('start_time')
        df = df.tz_convert('America/New_York')

        if regular_hours_only:
            df = df.between_time('9:30', '16:29')

        if resample_to:
            ohlc_dict = {'open':'first', 
                        'high':'max', 
                        'low':'min', 
                        'close':'last', 
                        'finished':'any', 
                        'vol':'sum'}

            df = df.resample(resample_to, offset=start_of_day).apply(ohlc_dict).dropna(how='any') 

        df[['open', 'high', 'low', 'close', 'vol']] = df[['open', 'high', 'low', 'close', 'vol']].apply(pd.to_numeric) 
        df = df.reset_index()
        df = df.drop(columns='finished')

        return df


    @retry(tries=3, delay=1)    
    def get_trade_status(self):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/positions/{self.instrument}'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        response = requests.get(url, headers=headers)
             
        # pprint(response.json())

        try:
            if float(response.json()['position']['long']['units']) > 0.0:
                trade_status = 'in_long'

            elif float(response.json()['position']['short']['units']) < 0.0:
                trade_status = 'in_short'
                
            else:
                trade_status = 'none'
        
        except:
            trade_status = 'none'

        return trade_status


    @retry(tries=3, delay=1)
    def count_global_open_positions(self):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/openPositions'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        response = requests.get(url, headers=headers)
        data = response.json()
        open_instruments = [position['instrument'] for position in data['positions']]

        return len(open_instruments)


    def calculate_half_kelly_risk_percentage(self, decimal_win_rate, average_win, average_loss):
        
        risk_percentage = 0.5 * (decimal_win_rate - ((1-decimal_win_rate) / (average_win/average_loss)))

        return round(risk_percentage, 2)


    @retry(tries=3, delay=1)
    def calculate_units_from_risk_percentage(self, risk_perc, entry_price, sl_price, foreign_conversion=False):
        
        log = self.get_timestamp()

        if risk_perc > 0.5:    # i.e 50% of balance

            log += '\n\n' + 'risk_perc too big! use R/100 not R'

            return 0

        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/summary'        

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}
        
        response = requests.get(url, headers=headers)
        log += '\n\n' + pformat(response.json(), indent=4, sort_dicts=False)

        balance = response.json()['account']['marginAvailable']  
        units = 0.99 * (float(balance) * risk_perc) / ((entry_price - sl_price))
        intrinsic_lev = float(entry_price) / (float(balance))

        log += '\n\n' + f'risk_perc={risk_perc}  entry_price={entry_price}  sl_price={sl_price}'
        log += '\n' + f'{round(units, 3)} units required.  intrinsic_leverage={intrinsic_lev:.3f}'

        # if foreign_conversion:

        #     url2 = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/pricing?instruments={self.account_currency}_{self.instrument[-3:]}'

        #     response2 = requests.get(url2, headers=headers)
        #     exchange_rate = response2.json()['prices'][0]['closeoutAsk']     ## should this block be at end of function?
        #     units = float(exchange_rate) * units

        actual_leverage = units * intrinsic_lev

        url3 = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/instruments?instruments={self.instrument}'

        response3 = requests.get(url3, headers=headers)
        data = response3.json()
        precision = data['instruments'][0]['tradeUnitsPrecision']
        max_leverage = int(1 / float(data['instruments'][0]['marginRate']))

        if actual_leverage > max_leverage:              

            units = 0.99 * max_leverage / intrinsic_lev
            actual_leverage = max_leverage
            log += '\n' + f'maximum leverage exceeded, limited to {round(units, 2)} units.  max_leverage={max_leverage}'

        if 0.98 * entry_price * (1 / (actual_leverage * 2)) < abs(entry_price - sl_price):
            
            units = 0.98 * (0.5 / (abs(entry_price - sl_price) / entry_price)) / intrinsic_lev
            log += '\n' + f'margin closeout price is hit before stop loss.  required_leverage={round(actual_leverage, 2)}  stop={100 * (abs(entry_price - sl_price) / entry_price)}%'
            log += '\n' + f'size limited to {round(units, 3)} units -> leverage={round(units * intrinsic_lev, 2)}'

        else:
            safety_factor = entry_price * (1 / (actual_leverage * 2)) / abs(entry_price - sl_price)
            log += '\n' + f'margin closeout price is {round(safety_factor, 2)} * stop distance'

        if precision == 0:
            
            return int(units), log
        
        return round(units, precision), log


    @retry(tries=3, delay=1)
    def calculate_units_from_leverage(self, leverage):
        "Short trades need negative units! Also (probably) requires get_pip_size() in calculation"
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/summary'        

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}
        
        response = requests.get(url, headers=headers)
        balance = response.json()['account']['balance']        
        
        url2 = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/pricing?instruments={self.instrument[:-4]}_{self.account_currency}'

        response2 = requests.get(url2, headers=headers)         
        pprint(response2.json())
        price = response2.json()['prices'][0]['closeoutAsk']

        intrinsic_lev = float(price) / float(balance)
        units = leverage / intrinsic_lev 

        print(f'requested leverage={leverage}, intrinsic_lev={intrinsic_lev}, units={units}')                   

        return round(units, 2)     # short units need to be negative!


    @retry(tries=2, delay=2)
    def stop_order_tp_sl(self, trigger_price, tp_price, sl_price, units, time_in_force=False):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/orders'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        if time_in_force == False:

            data = {'order':{'type':'STOP',                # or MARKET_IF_TOUCHED to avoid slippage?
                        'instrument':self.instrument,    
                        'units':units,   
                        'price':trigger_price,             # can be used with 'priceBound' to avoid being gapped
                        'timeInForce':'GTC',               
                        'positionFill':'DEFAULT',          # ...also guaranteed GLSO
                        'triggerCondition':'DEFAULT',
                        'takeProfitOnFill':{'price': tp_price},
                        'stopLossOnFill':{'timeInForce': 'GTC',     # is this right?
                                        'price': sl_price},}}
        else:

            data = {'order':{'type':'STOP',                    
                            'instrument':self.instrument,    
                            'units':units,   
                            'price':trigger_price,             
                            'timeInForce':'GTD',  
                            'gtdTime':generate(datetime.now(timezone.utc) + time_in_force),             
                            'positionFill':'DEFAULT',          
                            'triggerCondition':'DEFAULT',
                            'takeProfitOnFill':{'price': tp_price},
                            'stopLossOnFill':{'timeInForce': 'GTC', 
                                              'price': sl_price},}}

        response = requests.post(url, headers=headers, data=json.dumps(data))
        last_transaction_id = response.json()['lastTransactionID']
        side = 'LONG' if trigger_price > sl_price else 'SHORT'

        log = self.get_timestamp()
        # print(f'stop order... price={trigger_price}, tp_price={tp_price}, sl_price={sl_price}, units={units}')
        log += '\n\n' + f'{side} STOP ORDER  price={trigger_price}  tp_price={tp_price}  sl_price={sl_price}  units={units}'
        log += '\n' + f'time_in_force={str(time_in_force)} seconds'
        # pprint(response.json())
        log += '\n\n' + pformat(response.json(), indent=4, sort_dicts=False)
        # print(f'stop order transaction_id={last_transaction_id}')
        log += '\n\n' + f'stop order transaction_id={last_transaction_id}'
        log += '\n' + f'spread={self.get_spread(as_percentage=True)}%'

        return str(last_transaction_id), log


    @retry(tries=2, delay=2)
    def market_order_tp_sl(self, tp_price, sl_price, units):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/orders'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        data = {'order':{'type':'MARKET',
                        'instrument':self.instrument,    
                        'units':units,   
                        'timeInForce':'FOK',               
                        'positionFill':'DEFAULT',          
                        'takeProfitOnFill':{'price': tp_price},
                        'stopLossOnFill':{'timeInForce': 'GTC',     # is this right?
                                          'price': sl_price},}}


        response = requests.post(url, headers=headers, data=json.dumps(data))
        last_transaction_id = response.json()['lastTransactionID']

        self.get_timestamp()
        print(f'market order... tp_price={tp_price}, sl_price={sl_price}, units={units}')
        pprint(response.json())
        print(f'market order transaction_id={last_transaction_id}')        

        return str(last_transaction_id)


    @retry(tries=3, delay=1)
    def update_tp_sl(self, tp_price, sl_price):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/openTrades'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}
        
        response = requests.get(url, headers=headers)
        data = response.json()
        pprint(data)

        trade_id = [trade['id'] for trade in data['trades'] if trade['instrument'] == self.instrument][0]
        
        url2 = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/trades/{trade_id}/orders'

        data = {'takeProfit':{'timeInForce':'GTC',
                              'price':tp_price},
                'stopLoss':{'timeInForce':'GTC',
                            'price':sl_price}}

        response = requests.put(url2, headers=headers, data=json.dumps(data))


    @retry(tries=3, delay=1)
    def market_order_sl(self, sl_price, units):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/orders'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        data = {'order':{'type':'MARKET',
                        'instrument':self.instrument,    
                        'units':units,   
                        'timeInForce':'FOK',               
                        'positionFill':'DEFAULT',          
                        'stopLossOnFill':{'timeInForce': 'GTC',     # is this right?
                                          'price': sl_price},}}


        response = requests.post(url, headers=headers, data=json.dumps(data))
        last_transaction_id = response.json()['orderFillTransaction']['id']
        side = 'LONG' if units > 0 else 'SHORT'

        log = self.get_timestamp()
        # print(f'{side} MARKET ORDER  sl_price={sl_price}  units={units}')
        log += '\n\n' + f'{side} MARKET ORDER  sl_price={sl_price}  units={units}'
        # pprint(response.json())
        log += '\n\n' + pformat(response.json(), indent=4, sort_dicts=False)
        # print(f'market order transaction_id={last_transaction_id}')
        log += '\n\n' + f'stop order transaction_id={last_transaction_id}'
        log += '\n' + f'spread={self.get_spread(as_percentage=True)}%'
        
        return str(last_transaction_id), log


    @retry(tries=3, delay=1)
    def update_sl(self, sl_price, trade_id):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/openTrades'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}
        
        response = requests.get(url, headers=headers)
        data = response.json()
        pprint(data)
        
        url2 = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/trades/{trade_id}/orders'

        data = {'stopLoss':{'timeInForce':'GTC',
                            'price':sl_price}}

        response = requests.put(url2, headers=headers, data=json.dumps(data))        

    
    @retry(tries=3, delay=1)
    def close_positions(self):

        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/positions/{self.instrument}/close'

        headers = {'Content-type': 'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        data = {'longUnits':'ALL'}  
        data2 = {'shortUnits':'ALL'} 

        response = requests.put(url, headers=headers, data=json.dumps(data))
        response2 = requests.put(url, headers=headers, data=json.dumps(data2))

    
    def close_specified_position(self, trade_id):

        log = self.get_timestamp()
        log += '\n\n' + f'CLOSE POSITION  trade_id={trade_id}'

        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/trades/{trade_id}/close'

        headers = {'Content-type': 'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        response = requests.put(url, headers=headers)
        log += '\n\n' + pformat(response.json(), indent=4, sort_dicts=False)
        
        return log


    @retry(tries=3, delay=1)
    def get_pending_order_ids(self):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/pendingOrders'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}
        
        response = requests.get(url, headers=headers)
        data = response.json()
        pre_sort = [order for order in data['orders'] if 'instrument' in order]
        pending_orders = [order['id'] for order in pre_sort if order['instrument'] == self.instrument]

        return pending_orders


    @retry(tries=3, delay=1)
    def cancel_pending_orders(self, transaction_ids=[]):
        
        url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/pendingOrders'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}
        
        response = requests.get(url, headers=headers)
        data = response.json()
        pre_sort = [order for order in data['orders'] if 'instrument' in order]
        pending_orders = [order['id'] for order in pre_sort if order['instrument'] == self.instrument]

        if len(transaction_ids) > 0:
            pending_orders = [id for id in pending_orders if id in transaction_ids] 

        if len(pending_orders) > 0:
            for id in pending_orders:
                url2 = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/orders/{id}/cancel'

                print('cancel pending orders. transaction_ids={transaction_ids}')
                response = requests.put(url2, headers=headers)


    @retry(tries=2, delay=2)
    def one_cancels_other(self, time_in_force, transaction_ids=[]):
        
        end_time = generate(datetime.now(timezone.utc) + time_in_force)
        # print(f'one cancels other... transaction_ids={transaction_ids}')
        log = self.get_timestamp()
        log += '\n\n' +  f'ONE CANCELS OTHER  transaction_ids={transaction_ids}'

        if len(transaction_ids) != 2:
            print()

        while True:
            sleep(2)
            pending_orders = self.get_pending_order_ids()
            unwanted_orders = [id for id in pending_orders if id in transaction_ids]
            
            if len(unwanted_orders) == 1:
                log += '\n\n' + self.get_timestamp()
                self.cancel_pending_orders(unwanted_orders)
                # print(f"transaction_id {unwanted_orders} oco'd")
                log += '\n\n' + f"transaction_id {unwanted_orders} oco'd"

                break

            elif datetime.now(timezone.utc) > parser.parse(end_time):
                log += '\n\n' + self.get_timestamp()
                self.cancel_pending_orders(unwanted_orders)
                # print('oco time_in_force ended... both orders cancelled')
                log += '\n\n' + f'oco time_in_force ended... both orders ({unwanted_orders}) cancelled'

                break

        return log    


    @retry(tries=3, delay=1)
    def get_spread(self, other_instrument=False, as_percentage=False):

        if other_instrument:
            url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/pricing?instruments={other_instrument}'
        else:
            url = f'https://api-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/pricing?instruments={self.instrument}'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}

        response = requests.get(url, headers=headers)
        raw_spread = float(response.json()['prices'][0]['asks'][0]['price']) - float(response.json()['prices'][0]['bids'][0]['price'])

        if as_percentage:
            as_pct = (raw_spread / float(response.json()['prices'][0]['asks'][0]['price'])) * 100

            return float(f'{as_pct:.2}')
        
        else:
            
            return float(f'{raw_spread:.2}')


    @retry(tries=3, delay=1)
    def stream_prices(self):
        
        url = f'https://stream-fx{self.side}.oanda.com/v3/accounts/{self.account_id}/pricing/stream?instruments={self.instrument}'

        headers = {'Content-type':'application/json',
                   'Authorization': f'Bearer {self.api_token}'}
        
        r = requests.get(url, headers=headers, stream=True)
        r.raise_for_status()

        for n, line in enumerate(r.iter_lines()):
            if line: 
                decoded_line = line.decode('utf-8')
                if "HEARTBEAT" not in decoded_line:
                    pprint(json.loads(decoded_line)['closeoutAsk'])
                    pprint(json.loads(decoded_line)['closeoutBid'])
                    print()

            if n == 100:
                break


    def save_trade_id(self, trade_id:str, pyr=0):

        if pyr == 0:

            with open(f'persist_{self.bot_id}.txt', 'w') as file:
                file.write(trade_id)

        else:

            with open(f'persist_{self.bot_id}_{pyr}.txt', 'w') as file:
                file.write(trade_id)


    def get_last_trade_id(self, pyr=0):
    
        if pyr == 0:

            try:
                with open(f'persist_{self.bot_id}.txt') as file:
                    last_recorded_trade_id = file.read()

                    return last_recorded_trade_id
                
            except:
                    print('last trade_id not found')    

        else:

            try:
                with open(f'persist_{self.bot_id}_{pyr}.txt') as file:
                    last_recorded_trade_id = file.read()

                    return last_recorded_trade_id
                
            except:
                    print('last trade_id not found') 
                    return False                      


    def delete_saved_trade_ids(self):

        for fname in os.listdir():
            if fname.startswith(f'persist_{self.bot_id}'):
                os.remove(os.path.join(fname))                 # will this path work inside container?


    def get_timestamp(self):

        ny_tz = pytz.timezone("America/New_York")
        ny_time = datetime.now(ny_tz)
        # print(ny_time.strftime("%Y-%B-%d %H:%M:%S %Z"))

        london_tz = pytz.timezone("Europe/London")
        london_time = datetime.now(london_tz)
        # print(london_time.strftime("%Y-%B-%d %H:%M:%S %Z"))

        return f'{ny_time.strftime("%Y-%B-%d %H:%M:%S %Z")}\n{london_time.strftime("%Y-%B-%d %H:%M:%S %Z")}'


    def to_telegram(self, string='', image=False, txt_file=False):

        if image != False:

            with open(image, 'rb') as img_bytes:
                try:
                    requests.post(f'https://api.telegram.org/bot{self.telegram_token}/sendPhoto?chat_id={self.chat_id}', files={"photo": img_bytes})  
                except:
                    print('telegram fail1')

        elif txt_file != False:

            with open(txt_file, "r", encoding="utf-8") as file:
                string = file.read()

            message = f'{self.instrument}\n{self.bot_id}\n{string}'
            
            try:
                r = requests.post(f'https://api.telegram.org/bot{self.telegram_token}/sendmessage?chat_id={self.chat_id}&text={message}')
            except:
                print('telegram fail2')

        else:
            message = f'{self.instrument}\n{self.bot_id}\n{string}'

            try:
                r = requests.post(f'https://api.telegram.org/bot{self.telegram_token}/sendmessage?chat_id={self.chat_id}&text={message}')
            except:
                print('telegram fail3')

        print(message)


if __name__ == '__main__':

    oanda = OandaClient(bot_id='TEST')

    # print(oanda.calculate_units_from_risk_percentage(risk_perc=400/100, entry_price=1.1211, sl_price=1.00899, foreign_conversion=False))
    # units, log = oanda.calculate_units_from_risk_percentage(risk_perc=10/100, entry_price=28940, sl_price=26046, foreign_conversion=False)
    # oanda.to_telegram(log)

    # print(oanda.timestamp())
    # pprint(oanda.available_instruments(get_spreads=True, as_percentage=True))

    last_price = 0.0
    oanda.close_positions()

    while True:
        
        if oanda.get_trade_status() == 'none':
            df = oanda.get_candles(count=6, price='M', granularity='M30', resample_to='1h', regular_hours_only=False, start_of_day='00h00min')  # 1H
            current_price = df.iloc[-1]['close']
            
            if current_price > last_price:
                tp = round(current_price * 1.001, 0)
                sl = round(current_price / 1.001, 0)
                units = round(oanda.calculate_units_from_leverage(leverage=19))
                oanda.market_order_tp_sl(tp_price=tp, sl_price=sl, units=int(units))
            
            else: 
                tp = round(current_price / 1.001, 0)
                sl = round(current_price * 1.001, 0)
                units = round(oanda.calculate_units_from_leverage(leverage=19))
                oanda.market_order_tp_sl(tp_price=tp, sl_price=sl, units=int(-units))
            
            sleep(10)

        else:
            last_price = current_price
            print(oanda.get_timestamp())
            sleep(10)

    # id_str = oanda.market_order_sl(sl_price=29500, units=20)
    # oanda.save_trade_id(id_str)
    # sleep(3)
    # trade_id = oanda.get_last_trade_id()
    # print('ti', trade_id)
    # # oanda.update_sl(sl_price=30400, trade_id=trade_id)
    # sleep(3)
    # # oanda.update_sl(sl_price=30300, trade_id=trade_id)
    # # sleep(3)
    # oanda.close_positions()
    # oanda.cancel_pending_orders()

    # id_1 = oanda.market_order_sl(sl_price=29500, units=10)
    # oanda.save_trade_id(id_1, pyr=1)
    # sleep(10)
    # id_2 = oanda.market_order_sl(sl_price=29400, units=15)
    # oanda.save_trade_id(id_2, pyr=2)
    # sleep(5)
    # trade_id = oanda.get_last_trade_id(pyr=1)
    # log_1 = oanda.close_specified_position(trade_id=trade_id)
    # trade_id = oanda.get_last_trade_id(pyr=2)
    # log_2 = oanda.close_specified_position(trade_id=trade_id)
    # oanda.to_telegram(f'{log_1}\n\n{log_2})
    # sleep(5)
    # oanda.delete_saved_trade_ids()

    # id_1, log = oanda.stop_order_tp_sl(7750, tp_price=7770, sl_price=7710, units=100, time_in_force=timedelta(days=0, hours=0, minutes=10))
    # id_2, log = oanda.stop_order_tp_sl(7680, tp_price=7650, sl_price=7690, units=-100, time_in_force=timedelta(days=0, hours=0, minutes=10))
    # print('spread %', oanda.get_spread(as_percentage=True))
    # oanda.one_cancels_other(time_in_force=timedelta(days=0, hours=0, minutes=10), transaction_ids=[id_1, id_2])

    # oanda.cancel_pending_orders()

    # print(oanda.get_trade_status())

    # df = oanda.get_candles(count=3000, price='M', granularity='M30', resample_to='24h', regular_hours_only=False, start_of_day='18h00min')  # 1D
    # df = oanda.get_candles(count=3000, price='M', granularity='M30', resample_to='12h', regular_hours_only=False, start_of_day='5h00min')  # 12H
    # df = oanda.get_candles(count=3000, price='M', granularity='M30', resample_to='4h', regular_hours_only=False, start_of_day='01h00min')  # 4H
    # df = oanda.get_candles(count=3000, price='M', granularity='M30', resample_to='3h', regular_hours_only=False, start_of_day='02h00min')  # 3H
    # df = oanda.get_candles(count=3000, price='M', granularity='M30', resample_to='2h', regular_hours_only=False, start_of_day='01h00min')  # 2H
    # df = oanda.get_candles(count=3000, price='M', granularity='M30', resample_to='1h', regular_hours_only=False, start_of_day='00h00min')  # 1H

    # oanda.close_positions()
    # sleep(2)

    # print(oanda.calculate_units_from_risk_percentage(risk_perc=0.05, entry_price=7000, sl_price=6993, foreign_conversion=False, max_leverage=20))

    # oanda.stop_order_tp_sl(7463, tp_price=7580, sl_price=7400, units=1, time_in_force=timedelta(days=0, hours=0, minutes=1))
    
    # oanda.stop_order_tp_sl(7480, tp_price=7460, sl_price=7490, units=-1)

    # sleep(5)

    # oanda.cancel_pending_orders()

    # oanda.update_tp_sl(7610, 7517)
    # sleep(5)
    
    # oanda.close_positions()

    # print(oanda.calculate_half_kelly_risk_percentage(decimal_win_rate=0.60, average_win=0.18, average_loss=0.14))
