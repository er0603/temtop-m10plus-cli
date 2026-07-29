# Temtop M10+ BLE Reader

[English](README.md) | 繁體中文

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)

透過藍牙 LE 從電腦讀取 Temtop M10+ 的空氣品質數據，不需要原廠 App。

本專案獨立開發，與 Temtop / Elitech 無關。詳見[聲明](#聲明)。

```console
$ python -m temtop --mac AA:BB:CC:DD:EE:FF --text
PM2.5 2.8 ug/m3 | AQI 16 | CO2 824 ppm | TVOC 41 ppb | 25.2 C | 60 % | battery 4/4 | screen AQI
```

不加 `--text` 則輸出 JSON。以下省略了部分欄位，完整物件另含 `display_unit`、
`display_unit_code`、`display_factor_code`、`alarm_mode`、`device_guid`、
`device_name`、`device_address`、`frame_command` 與 `raw_hex`：

```json
{
  "pm2_5_ug_m3": 2.8,
  "temperature_c": 25.2,
  "temperature_f": 77.4,
  "humidity_percent": 60,
  "aqi": 16,
  "co2_ppm": 824,
  "tvoc_ppb": 41,
  "battery_bars": 4,
  "battery_percent": 100,
  "display_factor": "AQI",
  "device_time": "2026-07-29T13:29:07"
}
```

M10+ 的讀值由一個標準 BLE GATT service 提供，該 service 不使用配對、加密或認證：任一
client 連上後，裝置便自行推送讀值封包，約每 30 秒一筆。本工具以同樣的方式連線並解析封包，
取得的數據可自行記錄或繪圖。封包格式與各欄位 offset 記錄於
[docs/protocol.zh-TW.md](docs/protocol.zh-TW.md)，並附上資料來源。

## 安裝

需要 Python 3.10+ 與 bleak 3.x。Linux 上不需要 sudo。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

以下所有指令都在啟用的虛擬環境中執行。每次重新開啟終端機都需要再執行一次
`source .venv/bin/activate`，啟用後提示字元前會出現 `(.venv)`。

## 用法

先掃描裝置，再以位址讀取。掃描前請關閉手機上的 Temtop App，並讓 M10+ 螢幕保持開啟。

```bash
python -m temtop --scan
python -m temtop --mac AA:BB:CC:DD:EE:FF --text
```

裝置另外會回報自身設定，以及它自行記錄的取樣資料：

```bash
python -m temtop --mac AA:BB:CC:DD:EE:FF --params --text
# battery 4/4 | display C | screen AQI | logging off | firmware 26

python -m temtop --mac AA:BB:CC:DD:EE:FF --history --text
# 1/1 records, 18 bytes each
# 2026-07-29T14:00:00  PM2.5   2.9 | AQI  16 | CO2   785 ppm | ...
```

`--history` 會下載裝置自行記錄的取樣資料。若 `--params` 顯示 `logging off`，則無資料可
下載；記錄間隔需在裝置上設定。

讀值輸出至 stdout，進度訊息輸出至 stderr，因此可直接接管線：

```bash
python -m temtop --mac AA:BB:CC:DD:EE:FF 2>/dev/null | jq .co2_ppm
```

`battery_bars` 為裝置顯示的電量格數（0 至 4）。`battery_percent` 為格數乘以 25，裝置
未提供更細的解析度。`device_time` 來自裝置內部時鐘，與實際時間可能有偏差。

`display_factor` 為裝置螢幕當下顯示的讀值：`PM2.5`、`AQI`、`CO2`、`TVOC`，輪播時為
`auto`；`display_factor_code` 是原始的 1 至 5 索引。無論螢幕顯示哪一項，每個封包都帶有
全部六個感測值，因此此欄位僅反映裝置的顯示狀態，可由機體按鈕切換。

輸出內容可識別裝置：`device_address` 是 MAC，`device_guid`、`device_name` 與 `raw_hex`
都帶有那組 20 位數 GUID。公開貼出讀值前請先參閱[貢獻](#貢獻)。

## 參數

| 參數                    | 預設 | 說明                                   |
| ----------------------- | ---- | -------------------------------------- |
| `--mac ADDR`            |      | 連線至指定的 BLE 位址                  |
| `--name STR`            |      | 比對廣播名稱的子字串                   |
| `--scan`                |      | 列出附近裝置後結束                     |
| `--history`             |      | 下載歷史記錄，取代即時讀值             |
| `--params`              |      | 讀取裝置設定區塊，取代即時讀值         |
| `--probe-all`           | 關   | 名稱皆不符時，逐一連線所有裝置（較慢） |
| `--timeout SEC`         | 20   | 等待回覆的時間                         |
| `--connect-timeout SEC` | 30   | 等待建立連線的時間                     |
| `--scan-timeout SEC`    | 8    | 掃描持續時間                           |
| `--settle SEC`          | 2    | 連線後至寫入前的等待時間               |
| `--retries N`           | 2    | 每台裝置的嘗試次數                     |
| `--text`                | 關   | 輸出易讀摘要，取代 JSON                |
| `--lenient`             | 關   | 表頭或 checksum 不符時仍進行解析       |
| `--debug`               | 關   | 記錄每一筆原始通知                     |

未指定 `--mac` 與 `--name` 時，會比對符合 Temtop 廣播名稱樣式（`M10+_…`、`C1+_…`、
`S1+_…`）或具備廠商 service UUID 的裝置。`--scan`、`--history` 與 `--params` 三者不可
同時使用，每一個都會取代即時讀值。

## 注意事項

**connect timeout。** 請先關閉手機 App。BLE 同時僅允許一個連線，App 佔用連線期間只會
取得 connect timeout。

**距離過遠時連線失敗。** 在 −70 dBm 的環境下曾出現需嘗試三次才連線成功的情形，可調高
`--retries`。

**掃描沒有任何結果。** 請先確認藍牙已開啟：`bluetoothctl power on`。

**裝置電力。** 讀取會消耗裝置電力，因此本工具取得一筆封包後即中斷連線。無需每數秒
輪詢，間隔 5 至 60 分鐘讀取一次即足夠。

## 驗證狀態

驗證環境為單一台 M10+、韌體版本 26、Linux + BlueZ。
[docs/verification.zh-TW.md](docs/verification.zh-TW.md) 列出哪些項目已在實機上確認、
哪些依 byte 佈局實作但未實際出現過，以及哪些未進行研究。

## 測試

```bash
python -m tests            # 直接執行，不需要 pytest
python -m pytest
```

不需要實機。測資為從實機擷取的封包，以及
[docs/protocol.zh-TW.md](docs/protocol.zh-TW.md) 所列參考來源公開的向量。

## 貢獻

歡迎提出 issue 與 pull request，特別是
[docs/verification.zh-TW.md](docs/verification.zh-TW.md) 所列的未驗證項目。

若某個數值解析錯誤，請以 `--debug` 執行，並提供 `raw_hex` 該行與當時裝置螢幕顯示的
數值；兩者需一併提供才能判斷是哪個欄位解析錯誤。裝置型號與韌體版本亦有助於分析。

請注意輸出內容可以識別你的裝置：`device_address` 是 MAC，而 `device_guid`、
`device_name` 與 `raw_hex` 都帶有那組 20 位數 GUID，它位於每個封包的 byte 4–14。若不想
公開，把這十個位元組覆蓋掉即可——沒有任何解碼器會讀它們。

送出前請執行 `python -m tests`。

## 聲明

本專案獨立開發，與 Temtop / Elitech 無關，也未經其背書。「Temtop」、「M10+」、「C1+」、
「S1+」為本工具所讀取硬體的名稱。

repo 中不含任何廠商的程式碼。byte offset、scale、service UUID 與 command byte 取自
[docs/protocol.zh-TW.md](docs/protocol.zh-TW.md) 所列的公開來源，並在作者自有的裝置上
重新核對。

裝置的 BLE service 不使用配對、加密或認證，因此任何 BLE client 都可讀取。

## 授權

[MIT](LICENSE)
