# nba-wallet-track

要注意 wallet（Polymarket）の週次の記録。データの出どころは Polymarket の公開 API（Data API v2・Gamma）だけ。

- `config/watchlist.csv`：要注意の一覧（正）。行は消さず、外すときは status と removed_on を書く
- `config/settings.json`：封印の線・valid の線・呼び出しの上限ほか
- `wallet_track_api/`：収集のコード（Python 3.10 以上、標準ライブラリだけ）
- `.github/workflows/weekly.yml`：週次の収集。手動でも流せる
- `site/`：サイト用 JSON（GitHub Pages）。本体のサイトの `#/track` が読む
- `state/`：続きの情報（各 wallet の取り終えた時刻、市場の表、持ち高の写し、合計の写し）
- `ledger/`：台帳（決まり・収集の記録・呼び出し・仮説・区画を開いた記録）

## 決まり（ledger/rules.jsonl）
- この追跡の wallet・仮説は NBA の封印の期間（2026-11-27 12:00 UTC 以降）では確かめない
- NBA・NCAA の試合で予定の開始が封印の線以降か分からない市場、NCAA の市場は、保存する前に捨てる
- 生の約定（1 約定ずつの行）はどこにも書かない。書くのは市場ごとの合計と、Polymarket が作った合計の写し
- 表示名・画像・X の名前の欄は受け取ったらすぐ捨てる。アドレスだけで扱う
- 注文は出さない。持ち主は調べない
