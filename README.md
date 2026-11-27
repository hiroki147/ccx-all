# Summary of analysis data for Cube Creator X
I’ve uploaded some Cube Creator X analysis data, analysis tools, and modding tools—just a rough collection.  
Please use it in a way that does not cause any inconvenience to others.
# 日本語 キューブクリエイターXの解析情報まとめ
キューブクリエイターXの解析情報、解析ツール、改造ツールを雑に上げました  
迷惑にならない範囲でお使いください
# CCX to Minecraft
1. Download ccx_world.py, ccx2mc, ccx_studio.py (not the v3 version),blockmap.json and place them into the game's installation folder.
2. Launch the studio once, then run the following command: `python3 ccx2mc.py convert data/adv_wld_00_01.sav -o out_region --map blockmap.json`
3. Generate a world in Minecraft (version 1.20.1 or later), then exit the game.  Clear the contents of the `saves/(worldname)/dimensions/minecraft/overworld/region/` directory, and move all the files from the previously generated `out_region/` folder into it.
4. Enjoying Minecraft!
# 日本語 CCXからMinecraftへ
1. `ccx_world.py`、`ccx2mc`、`ccx_studio.py`（v3バージョンではないもの）、および `blockmap.json` をダウンロードし、ゲームのインストールフォルダに配置します。
2. Studioを一度起動してから、以下のコマンドを実行します：`python3 ccx2mc.py convert data/adv_wld_00_01.sav -o out_region --map blockmap.json`
3. Minecraft（バージョン1.20.1以降）でワールドを新規作成し、ゲームを終了します。`saves/(ワールド名)/dimensions/minecraft/overworld/region/` ディレクトリの中身をすべて削除し、先ほど生成された `out_region/` フォルダ内のファイルをすべてそのディレクトリに移動します。
4. Minecraftをお楽しみください！
