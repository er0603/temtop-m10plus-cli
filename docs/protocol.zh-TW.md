# Temtop M10+ BLE 協議

[English](protocol.md) | 繁體中文 · [← README](../README.zh-TW.md)

同一套協議也用於 Temtop C1+ 與 S1+。欄位差異標註於下。

## 連線方式

| | |
|---|---|
| Service | `00010203-0405-0607-0809-0a0b0c0d1910` |
| Notify | `00010203-0405-0607-0809-0a0b0c0d2b10` |
| Write | `00010203-0405-0607-0809-0a0b0c0d2b11` |

廣播名稱為 `M10+_<20 位十進位數字>`，該串數字即裝置 GUID，每個封包中亦帶同一組。廣播
封包不含感測資料，僅有名稱與 manufacturer data 中的 ASCII 字串 `M10+`，因此讀取數值
必須建立 GATT 連線。

連線後裝置每約 10 秒會主動推送一個 `0xE1` 封包，無需先行寫入。ESPHome 設定中的
`[0x01, 0x01]` 寫入為選用，非必要條件。

## 封包格式

```
請求: 5A A5 <len>    <cmd> <guid[10]> <body...> <checksum>
回應: D5 C8 <status> <cmd> <guid[10]> <payload...> <checksum>

len      = len(body) + 11
checksum = sum(frame[2:-1]) & 0xFF
```

GUID 為十進位編碼，非 hex：`"9015..."` 對應 bytes `90, 15, ...`，即
`0x5A, 0x0F, ...`。

實測封包長度：M10+ 47 bytes、C1+ 47、S1+ 46。

多個 notification 不可串接後再解析。每個 notification 即為一個完整封包，串接會使所有
offset 位移。

## 指令

| cmd | 用途 |
|---|---|
| `0x80` | 讀取當前數值 |
| `0x84` | 讀取裝置設定 |
| `0x87` | 歷史記錄 metadata |
| `0x88` | 歷史記錄內容 |
| `0xE1` | 裝置主動推送 |

本工具送出的每個請求，body 均為一個 byte 的 `0x01`。

`0x80` 與 `0xE1` 的 payload 佈局相同，因此兩者皆可用於解析數值。

## 即時數值佈局

Offset 為相對於整個回應封包的絕對位置，big-endian。

| Offset | 欄位 | 編碼 |
|---|---|---|
| 15–16 | 年 | u16 |
| 17 | 月 | u8 |
| 18 | 日 | u8 |
| 19 | 時 | u8 |
| 20 | 分 | u8 |
| 21 | 秒 | u8 |
| 22–23 | PM2.5 | u16 ÷ 10 → µg/m³ |
| 24–25 | 溫度 | **有號** i16 ÷ 10 → °C |
| 26–27 | 濕度 | u16，M10+ 為整數 % |
| 28–29 | AQI | **u16** |
| 30–31 | CO₂ | u16 → ppm |
| 32–33 | TVOC | u16 → ppb |
| 34 | 電量 | u8，格數 0 至 4 |
| 35 | 顯示單位 | u8，`2` = °F，其他為 °C |
| 39 | 警報模式 | u8，未確認 |

offset 24–25 的溫度一律為攝氏，與裝置的顯示設定無關；byte 35 僅代表顯示偏好。

電量僅有 0 至 4 格，裝置未提供更細的解析度，因此任何百分比皆為換算值。本專案採用
格數 × 25。

`device_time` 來自裝置內部 RTC，實測與實際時間存在偏差，僅供參考。

## 裝置設定（0x84）

以下為相對於整個回應封包的絕對位置。

| Offset | 欄位 | 編碼 |
|---|---|---|
| 14 | 電量 | u8，格數 0 至 4 |
| 15 | 顯示單位 | u8，`2` = °F，其他為 °C |
| 16–17 | 記錄間隔 | u16 秒；`0` 表示記錄功能未啟用 |
| 18 | AQI 標準 | u8 |
| 19 | 警報模式 | u8 |
| 20 | 警報燈（黃） | u8 |
| 21 | 警報燈（紅） | u8 |
| 23 | 時間格式 | u8 |
| 24–25 | 韌體版本 | u16 |

上游參考另於 offset 26 讀取一個 `work_mode`。實測 M10+ 的此回應僅有 27 bytes，
offset 26 即為 checksum 的位置，因此本工具不輸出該欄位，以避免將 checksum 當作資料。

offset 22 目前無任何來源提出說明。

## 歷史記錄（0x87 和 0x88）

先以 `0x87` 取得筆數，再重複送出 `0x88` 直到收滿。每次 `0x88` 的請求內容相同，游標由
裝置端自行推進。

`0x87` 的回應：

| Offset | 欄位 | 編碼 |
|---|---|---|
| 14 | ready | `0x01` 為有資料，`0x00` 為無資料 |
| 15–16 | 總筆數 | u16 |
| 17–18 | 每筆長度 | u16 bytes |

每筆長度由裝置自行回報，因此不需依機種推測。目前觀察到的兩個機種皆回報 18。

`0x88` 的回應：記錄自 offset 17 排至 checksum 之前，其長度必為「每筆長度」的整數倍。

一筆 18 bytes 的內容：

| Offset | 欄位 | 編碼 |
|---|---|---|
| 0–1 | 年 | u16 |
| 2 | 月 | u8 |
| 3 | 日 | u8 |
| 4 | 時 | u8 |
| 5 | 分 | u8 |
| 6–7 | PM2.5 | u16 ÷ 10 → µg/m³ |
| 8–9 | 溫度 | **有號** i16 ÷ 10 → °C |
| 10–11 | 濕度 | u16，M10+ 為整數 % |
| 12–13 | AQI | u16 |
| 14–15 | CO₂ | u16 → ppm |
| 16–17 | TVOC | u16 → ppb |

記錄不含秒數欄位。

上游參考將 6–7、12–13、16–17 標為未知，因其對應的 C1+ 不具備 PM2.5、AQI、TVOC 三個
感測器，這幾個欄位恆為 0。本專案的識別方式為：從實機下載一筆歷史記錄，與半小時前的
即時讀值比對——溫度至小數位相同、AQI 完全相同，PM2.5、濕度、TVOC 各相差一階。

若 `0x84` 回報的記錄間隔為 `0`，表示記錄功能未啟用，亦無資料可下載。

## ESPHome 設定的三個解碼錯誤

廣泛流傳的 [ESPHome 設定][gist]中有三個欄位解碼錯誤，本專案均已修正。

| 欄位 | ESPHome | 正確 | 影響 |
|---|---|---|---|
| AQI | `x[29]` | 28–29 的 u16 | AQI 上限為 500，單一 byte 會使 312 繞回 56 |
| 溫度 | 無號 | 有號 i16 | 0 °C 以下會解為約 6553 °C |
| 單位旗標 | `0` = °C | `2` = °F，其他 °C | 以 `== 0` 作為條件會使溫度輸出為 null |

## 濕度編碼因型號而異

此欄位在各型號間確實不同，數值不可跨型號套用。

- **M10+：整數百分比。** 實機驗證，byte 26–27 = `0x0041` = 65 → 65 %RH。若除以 10 會
  得到 6.5 %RH，與當時的實際環境不符。
- **C1+ / S1+：十分之一百分比。** `0x01FC` = 508 → 50.8 %RH，依據上游協議參考與兩個
  社群專案的實作。

C1+ 另不具備 PM2.5，AQI 的位置改為 CO₂。

## 未確認的欄位

byte 39 的兩份來源說法不一致。上游協議參考讀取單一 byte，命名為 `alarm_mode`；
[Wesseldr 的 C1+ 筆記][wesseldr]讀取 38–39 的 u16，命名為「聲音警報啟用」。測試裝置上
兩種讀法皆為 `1`，現有資料無法區分，因此本專案僅輸出原始 byte，不做解讀。

其他未知欄位：36–37 與 40–41（已確認不是充電狀態）、42–43（C1+ 上為時鐘格式）、
44–46（結尾常數，可能是另一層 checksum）。

另有第二個廠商 service `…1912` 與 characteristic `…2B12`，掃描時可見，但尚未研究；
裝置端的歷史記錄可能位於此處。

## 資料來源

| 來源 | 提供的內容 |
|---|---|
| [georgerapeanu/Temtop-data-extractor][rust] | 本文件的封包格式與 offset 依據此份。本專案使用的 offset 均在實機 M10+ 上重新核對，[verification.zh-TW.md](verification.zh-TW.md) 記錄哪些已確認、哪些未確認。來源衝突時以此為準。 |
| [vatirim 的 ESPHome M10+ 設定][gist] | 最早的 M10+ offset 與 `[0x01, 0x01]` 請求 |
| [Wesseldr 的 C1+ 版本][wesseldr] | 電量格數、顯示單位、時鐘欄位 |
| [JohnJocoo/hacs-temtop][hacs] | 由 iOS HCI capture 取得的 frame 與 checksum 規則 |
| [dmosler/temtop-s1plus-homeassistant][s1] | S1+ 的濕度編碼與封包長度 |
| [perrdog/temtop-c1plus-homeassistant][c1] | 獨立驗證溫度為有號 |

本專案獨立驗證的項目：M10+ 濕度為整數百分比、廣播不含感測資料、byte 35 在實機上回傳
`1`（= °C），以及上游標為未知的三個歷史記錄欄位實為 PM2.5、AQI、TVOC。作為測試資料的
實機封包存於 `tests/fixtures.py`。

[gist]: https://gist.github.com/vatirim/3f969abfff9809c5752710e44f3879d8
[wesseldr]: https://gist.github.com/Wesseldr/0bf00e01ac0519a3ec95aba711baea31
[rust]: https://github.com/georgerapeanu/Temtop-data-extractor
[hacs]: https://github.com/JohnJocoo/hacs-temtop
[s1]: https://github.com/dmosler/temtop-s1plus-homeassistant
[c1]: https://github.com/perrdog/temtop-c1plus-homeassistant
