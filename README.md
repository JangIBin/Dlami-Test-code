# DLAMIテストスイート(pytest+boto3)

このリポジトリは、DLAMI設計書(v0.1)を基準に**配布検証テスト**を自動化するためのpytestスイートです。
AWSの資格証明と権限が必要であり、ローカルで実行します。

## 準備物
1. Python 3.10+
2. 仮想環境の作成後の依存性のインストール:
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```
3. AWS 資格証明設定（SSO またはプロファイル）。 必要に応じて環境変数「AWS_PROFILE」を指定してください。
4. config.yml`ファイル準備:
- 「config.example.yml」をコピーして値を満たします。
- **instance_id**を直接指定するか、'tag_filters'でProject(そして必要に応じてEnv)タグを使って対象インスタンスを探します。

## 実行
```bash
pytest -q
# または構成ファイル パスを環境変数として指定
DLAMI_TEST_CONFIG=./config.yml pytest -q
```

## テスト項目の要約
- SSM公開パラメータでAMI IDを照会し、当該AMIが実際に存在/使用可能('available`)であるか検証
- 対象EC2インスタンス探索（InstanceIdまたはタグ）、タイプ/タグ/ステータス確認
- SSM管理の有無を確認(インスタンスが Online であること)
- IAM Instance Profileに「Amazon SS MManaged Instance Core」が付与されているか確認
- セキュリティグループInboundポリシー(原則:0.例外:8888/TCP を 社 内 CIDR のみ許可)
- EBSボリューム:ルートボリュームサイズ/IOPS/Throughput及びタイプ(gp3)、データボリューム存在時のサイズ確認
- （オプション）SSMコマンド実行テスト:「AWS-RunShellScript」で「echo hello」実行および成功可否

>注意:実際の環境によってタグ/命名規則が異なる場合があります。 必要に応じて 'tests/utils'。py`と設定ファイルを調整してください。
