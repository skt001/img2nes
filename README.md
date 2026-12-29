# pic2rom

画像をレトロゲーム機のタイル・パレット形式へ変換し、そのまま表示できる
ROMまで作る道具です。対象はNES、ゲームボーイ、スーパーファミコン、
メガドライブ、PCエンジンの5機種です。

機種は2系統に分かれます。NESとゲームボーイは4色1パレットで、
最小構成のROMに1枚絵や背景を入れます。スーパーファミコン、
メガドライブ、PCエンジンはタイルごとにパレットを選ぶ方式で、
色数は多い代わりにROMも大きくなります。

![星月夜 nes-full](docs/sample/starry-night-nes-full.png)
![神奈川沖浪裏 gb-fs](docs/sample/great-wave-gb-fs.png)
![星月夜 snes](docs/sample/starry-night-snes.png)

## すぐ試す

必要なものはuvです。各スクリプトの先頭に依存（PillowとNumPy）が
書いてあるので、`uv run`で実行すると自動で揃います。比率を合わせてから
変換する流れをパイプでつなぐと、1行でROMまで作れます。

```sh
uv run frame.py docs/sample/starry-night.jpg --aspect nes --basis height -o - | uv run pic2rom.py - --preset nes-full -o out-nes --rom out-nes.nes
uv run frame.py docs/sample/great-wave.jpg --aspect gb -o - | uv run pic2rom.py - --preset gb -o out-gb --rom out-gb.gb
uv run frame.py docs/sample/starry-night.jpg --aspect snes --basis height -o - | uv run pic2rom.py - --preset snes -o out-snes --rom out-snes.sfc
uv run pic2rom.py docs/sample/great-wave.jpg --preset md -o out-md --rom out-md.bin
uv run pic2rom.py docs/sample/great-wave.jpg --preset pce -o out-pce --rom out-pce.pce
```

出力フォルダにはタイルデータ（tiles.chr）、配置データ
（nametable.binまたはtilemap.bin）、パレット（palette.bin）、
プレビュー画像（preview.png）が入ります。preview.pngは出力した
バイナリから復号した結果なので、実機で出る絵そのものです。

## プリセット

おすすめの設定はプリセットにまとめてあります。背景用はタイル数を
絞って残りを文字やUIに回せる設定、全画面用はタイルを使い切る設定です。

```sh
uv run pic2rom.py --preset help
```

一覧には各プリセットを個別オプションで再現する方法も表示されます。
プリセットの中身は個別オプションで上書きできます。

```sh
uv run pic2rom.py docs/sample/starry-night.jpg --preset nes-bg --tiles 128 -o out --rom out.nes
```

最小の使い方は `--usage`、引数の詳しい解説は `-h` で表示されます。

## 構成

- `frame.py` - 拡大縮小せず、比率に合わせて中央で切るか黒帯を付ける。
  全機種共通の前処理で、標準入出力のパイプに対応する
- `pic2rom.py` - 入口。プリセットと個別オプションを受けて変換とROM生成を行う
- `lib/` - 変換エンジンとROM生成。pic2rom.pyから読み込まれるほか、
  パス付きで単独実行もできる
- NES / ゲームボーイ系
  - `lib/quantize.py` - 4色化。カラー（Pillowの減色）、網掛け、誤差拡散の白黒
  - `lib/tiles.py` - タイル化とタイル数上限への統合
  - `lib/nes4.py` - NESパレット、タイル統合、CHR化の共通部
  - `lib/nes_rom.py` / `lib/gb_rom.py` - 表示専用ROM生成。NESはNROM
    （PRG 16KB、CHR 8KB）、ゲームボーイはMBCなし32KB
- スーパーファミコン / メガドライブ / PCエンジン系
  - `lib/snes_palettes.py` - タイル単位パレット割り当てのエンジン。
    誤差拡散と順序ディザに対応する
  - `lib/md_pce_palettes.py` - メガドライブとPCエンジンの色丸めと
    バイナリ形式
  - `lib/tilelimit.py` - タイル数上限への統合。表示色の距離で寄せ、
    パレットと反転方向を選び直す
  - `lib/snes_rom.py` / `lib/md_rom.py` / `lib/pce_rom.py` - 表示専用ROM生成。
    スーパーファミコンはLoROM、PCエンジンはHuCard形式

各コマンドは単独でも使えます。例えば4色化だけ、タイル化だけを
パイプでつなぐこともできます。

```sh
uv run frame.py docs/sample/starry-night.jpg --aspect nes --basis height -o - | uv run lib/quantize.py - -o - --pillow --size 256x240 | uv run lib/tiles.py - -o out-nes --tiles 256
```

## 方式について

減色の要点は、属性テーブルの境界を考えずに色数を絞り、タイルパターン
前提で絵を作ることです。NESとゲームボーイは画面全体で4色だけを使い、
タイルが上限を超えたら表示色の距離で似たタイルを統合します。
白黒は網掛けと誤差拡散が階調を担います。

他機種はタイルごとにパレットを割り当てます。パレットの空席は
誤差の大きい色へ置き直し、重複した枠へは格子近傍の色を補充して
誤差拡散の混色材料にします。タイル数を絞る場合は表示色の距離で
統合し、パレットと反転方向の選び直しを往復させます。

方式の根拠と測定結果は[技術文章](docs/README.md)にまとめてあります。
機種ごとの形式、減色とタイル統合の方式、タイル数と画質の関係、
検証の状態を分けています。

使用例の `docs/sample/starry-night.jpg`（ゴッホ「星月夜」）と
`docs/sample/great-wave.jpg`（葛飾北斎「神奈川沖浪裏」）は、
どちらもパブリックドメインの絵画をWikimedia Commonsから
取得したサンプル画像です。
原画と機種ごとの変換結果は[サンプルと変換結果](docs/sample.md)に
あります。

## TODO

- 実機と実エミュレータで各機種のROM表示を確認する
- スプライトや文字タイルと同居させる場合のCHR配置例を用意する
