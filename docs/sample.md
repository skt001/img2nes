# サンプルと変換結果

パブリックドメインの絵画2枚を、代表的なプリセットで変換した
結果です。原画、プレビュー画像、表示ROMを `sample/` に
置いてあります。プレビューは出力バイナリから復号した絵で、
ROMで表示される絵そのものです。

- [starry-night.jpg](sample/starry-night.jpg) -
  ゴッホ「星月夜」（1889年）。Wikimedia Commonsから取得
- [great-wave.jpg](sample/great-wave.jpg) -
  葛飾北斎「神奈川沖浪裏」（1831年頃）。Wikimedia Commonsから取得

変換は、比率を機種に合わせてからプリセットで変換する流れです。
例えばNES全画面は次の1行で再現できます。

```sh
python3 frame.py docs/sample/starry-night.jpg --aspect nes --basis height -o - | python3 pic2rom.py - --preset nes-full -o out-nes --rom out-nes.nes
```

## 星月夜

| プリセット | サイズ | タイル数 | ROM |
|---|---|---|---|
| nes-full | 256x240 | 256 | [24,592バイト](sample/starry-night-nes-full.nes) |
| nes-bg | 128x120 | 64 | [24,592バイト](sample/starry-night-nes-bg.nes) |
| gb | 160x144 | 256 | [32,768バイト](sample/starry-night-gb.gb) |
| gb-fs | 160x144 | 256 | [32,768バイト](sample/starry-night-gb-fs.gb) |
| snes | 256x224 | 896 | [65,536バイト](sample/starry-night-snes.sfc) |
| snes-bg | 256x224 | 225 | [65,536バイト](sample/starry-night-snes-bg.sfc) |
| md | 320x224 | 1,009 | [65,536バイト](sample/starry-night-md.bin) |
| pce | 256x224 | 896 | [65,536バイト](sample/starry-night-pce.pce) |

![星月夜 nes-full](sample/starry-night-nes-full.png)
![星月夜 nes-bg](sample/starry-night-nes-bg.png)
![星月夜 gb](sample/starry-night-gb.png)
![星月夜 gb-fs](sample/starry-night-gb-fs.png)
![星月夜 snes](sample/starry-night-snes.png)
![星月夜 snes-bg](sample/starry-night-snes-bg.png)
![星月夜 md](sample/starry-night-md.png)
![星月夜 pce](sample/starry-night-pce.png)

## 神奈川沖浪裏

| プリセット | サイズ | タイル数 | ROM |
|---|---|---|---|
| nes-full | 256x240 | 256 | [24,592バイト](sample/great-wave-nes-full.nes) |
| nes-bg | 128x120 | 64 | [24,592バイト](sample/great-wave-nes-bg.nes) |
| gb | 160x144 | 256 | [32,768バイト](sample/great-wave-gb.gb) |
| gb-fs | 160x144 | 256 | [32,768バイト](sample/great-wave-gb-fs.gb) |
| snes | 256x224 | 896 | [65,536バイト](sample/great-wave-snes.sfc) |
| snes-bg | 256x224 | 211 | [65,536バイト](sample/great-wave-snes-bg.sfc) |
| md | 320x224 | 1,120 | [65,536バイト](sample/great-wave-md.bin) |
| pce | 256x224 | 896 | [65,536バイト](sample/great-wave-pce.pce) |

![神奈川沖浪裏 nes-full](sample/great-wave-nes-full.png)
![神奈川沖浪裏 nes-bg](sample/great-wave-nes-bg.png)
![神奈川沖浪裏 gb](sample/great-wave-gb.png)
![神奈川沖浪裏 gb-fs](sample/great-wave-gb-fs.png)
![神奈川沖浪裏 snes](sample/great-wave-snes.png)
![神奈川沖浪裏 snes-bg](sample/great-wave-snes-bg.png)
![神奈川沖浪裏 md](sample/great-wave-md.png)
![神奈川沖浪裏 pce](sample/great-wave-pce.png)

タイル数は変換結果の実効タイル数です。snes-bgは上限256タイルに
対して225タイルと211タイルで、再最適化の往復で未使用の代表が
落ちた分だけ上限より少なくなっています
（[検証の状態](verification.md)）。
