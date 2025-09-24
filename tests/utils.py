import os
import yaml
import boto3
from typing import Dict, Any, List, Optional
from dataclasses import dataclass

@dataclass
class Config:
    region: str
    project_name: str
    env_code: str | None
    ssm_param_path: str
    instance_type: str | None
    root_size: int
    root_iops: int
    root_throughput: int
    data_size: int
    open_jupyter_to_corp: bool
    corp_cidr: str
    run_ssm_command_test: bool
    instance_id: str | None
    tag_filters: Dict[str, str]

def load_config() -> Config:
    path = os.getenv("DLAMI_TEST_CONFIG", "config.yml")
    with open(path, "r") as f:
        raw = yaml.safe_load(f)

    tag_filters = raw.get("tag_filters") or {}
    env_code = raw.get("env_code")

    return Config(
        region=raw["region"],
        project_name=raw["project_name"],
        env_code=env_code,
        ssm_param_path=raw["ssm_param_path"],
        instance_type=raw.get("instance_type"),
        root_size=int(raw["root_volume"]["size_gib"]),
        root_iops=int(raw["root_volume"]["iops"]),
        root_throughput=int(raw["root_volume"]["throughput_mib"]),
        data_size=int(raw["data_volume"]["size_gib"]),
        open_jupyter_to_corp=bool(raw.get("open_jupyter_to_corp", False)),
        corp_cidr=str(raw.get("corp_cidr", "10.0.0.0/8")),
        run_ssm_command_test=bool(raw.get("run_ssm_command_test", False)),
        instance_id=raw.get("instance_id"),
        tag_filters=tag_filters,
    )

def clients(region: str):
    session = boto3.session.Session(region_name=region)
    return {
        "ec2": session.client("ec2"),
        "ssm": session.client("ssm"),
        "iam": session.client("iam"),
        "cf": session.client("cloudformation"),
    }

def find_instance_id(ec2, cfg: Config) -> str:
    if cfg.instance_id:
        return cfg.instance_id

    filters = [{"Name": "tag:Project", "Values": [cfg.project_name]}]
    if cfg.env_code:
        filters.append({"Name": "tag:Env", "Values": [cfg.env_code]})
    for k, v in (cfg.tag_filters or {}).items():
        if k in ("Project", "Env"):
            # already covered by project/env
            continue
        filters.append({"Name": f"tag:{k}", "Values": [v]})
    filters.append({"Name": "instance-state-name", "Values": ["pending","running","stopping","stopped"]})

    res = ec2.describe_instances(Filters=filters)
    instances = []
    for r in res.get("Reservations", []):
        for i in r.get("Instances", []):
            instances.append(i)

    if not instances:
        raise AssertionError("조건에 맞는 EC2 인스턴스를 찾지 못했습니다. config.yml의 instance_id 또는 tag_filters를 확인하세요.")

    # 가장 최신 LaunchTime의 인스턴스를 선택
    instances.sort(key=lambda x: x["LaunchTime"], reverse=True)
    return instances[0]["InstanceId"]

def get_instance(ec2, instance_id: str) -> dict:
    res = ec2.describe_instances(InstanceIds=[instance_id])
    return res["Reservations"][0]["Instances"][0]

def get_security_groups(ec2, instance: dict) -> list[dict]:
    sg_ids = [g["GroupId"] for g in instance["SecurityGroups"]]
    res = ec2.describe_security_groups(GroupIds=sg_ids)
    return res["SecurityGroups"]

def get_attached_volumes(ec2, instance_id: str) -> list[dict]:
    res = ec2.describe_volumes(Filters=[{"Name":"attachment.instance-id","Values":[instance_id]}])
    return res["Volumes"]

def get_instance_profile_roles(iam, instance: dict) -> list[dict]:
    prof = instance.get("IamInstanceProfile")
    if not prof:
        return []
    arn = prof["Arn"]  # arn:aws:iam::123456789012:instance-profile/Name
    name = arn.split("/")[-1]
    ip = iam.get_instance_profile(InstanceProfileName=name)["InstanceProfile"]
    return ip.get("Roles", [])

def role_has_ssm_core(iam, role: dict) -> bool:
    # 관리형 정책 AmazonSSMManagedInstanceCore 가 부착되어 있는지 확인
    # 정책 ARN: arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
    attached = iam.list_attached_role_policies(RoleName=role["RoleName"])["AttachedPolicies"]
    return any(p["PolicyArn"].endswith("/AmazonSSMManagedInstanceCore") for p in attached)

def ssm_is_online(ssm, instance_id: str) -> bool:
    # InstanceIds フィルタを使用してステータス確認
    res = ssm.describe_instance_information(
        Filters=[{"Key":"InstanceIds","Values":[instance_id]}]
    )
    info = res.get("InstanceInformationList", [])
    if not info:
        return False
    return info[0]["PingStatus"] == "Online"
