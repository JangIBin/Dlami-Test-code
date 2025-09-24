import os
import time
import pytest
from botocore.exceptions import ClientError

from .utils import load_config, clients, find_instance_id, get_instance, get_security_groups, get_attached_volumes, get_instance_profile_roles, role_has_ssm_core, ssm_is_online

cfg = load_config()
cli = clients(cfg.region)
ec2 = cli["ec2"]
ssm = cli["ssm"]
iam = cli["iam"]

@pytest.mark.order(1)
def test_ssm_parameter_and_ami_exists():
    """SSM 공개 파라미터에서 AMI ID를 얻고, 실제 AMI가 존재/사용가능해야 한다."""
    # 1) SSM 파라미터 조회
    param = ssm.get_parameter(Name=cfg.ssm_param_path)
    ami_id = param["Parameter"]["Value"]
    assert ami_id.startswith("ami-")

    # 2) AMI 존재/상태 확인
    imgs = ec2.describe_images(ImageIds=[ami_id])["Images"]
    assert imgs, f"이미지 {ami_id} 를 찾을 수 없습니다"
    img = imgs[0]
    assert img.get("State","available") == "available"
    # 아키텍처 검증 (설계 기본은 x86_64 Ubuntu 22.04)
    assert img.get("Architecture") in ("x86_64","arm64")  # 일부 변형 대비
    # 가시성 등 추가 체크는 계정/리전 정책에 따라 달라질 수 있어 최소한만 확인

@pytest.mark.order(2)
def test_instance_discovery_and_basic_properties():
    instance_id = find_instance_id(ec2, cfg)
    inst = get_instance(ec2, instance_id)
    assert inst["State"]["Name"] in ("running","stopped","pending")

    # 타입 확인
    if cfg.instance_type:
        assert inst["InstanceType"] == cfg.instance_type

    # 태그 확인 (Project 필수, Env는 선택)
    tags = {t["Key"]: t["Value"] for t in inst.get("Tags",[])}
    assert tags.get("Project") == cfg.project_name
    if cfg.env_code:
        assert tags.get("Env") == cfg.env_code

@pytest.mark.order(3)
def test_ssm_online_and_iam_profile():
    instance_id = find_instance_id(ec2, cfg)

    # SSM Online 확인 (Stopped 상태면 Online 아님일 수 있음)
    online = ssm_is_online(ssm, instance_id)
    # 최소 보증: stopped인 경우도 있으니, 실행 중일 때 반드시 Online 이어야 함
    inst = get_instance(ec2, instance_id)
    if inst["State"]["Name"] == "running":
        assert online, "SSM Online 이어야 합니다 (에이전트/엔드포인트/IAM 확인 필요)"
    # IAM Instance Profile에 SSM Core 정책이 있는지 확인
    roles = get_instance_profile_roles(iam, inst)
    assert roles, "Instance Profile/Role 이 누락되었습니다"
    assert any(role_has_ssm_core(iam, r) for r in roles), "AmazonSSMManagedInstanceCore 가 Role에 필요합니다"

@pytest.mark.order(4)
def test_security_group_inbound_policy():
    instance_id = find_instance_id(ec2, cfg)
    inst = get_instance(ec2, instance_id)
    sgs = get_security_groups(ec2, inst)

    # 인바운드 규칙 검사
    all_ingress = []
    for sg in sgs:
        all_ingress.extend(sg.get("IpPermissions", []))

    if not cfg.open_jupyter_to_corp:
        # 원칙: 인바운드 0 (SSH/HTTP/HTTPS 포함)
        # 단, 다른 운영 규칙이 있으면 예외가 있을 수 있으므로 "8888 포트가 열려있지 않음"을 강하게 보증
        for perm in all_ingress:
            from_p = perm.get("FromPort")
            to_p = perm.get("ToPort")
            if from_p is not None and to_p is not None:
                assert not (from_p <= 8888 <= to_p), "8888 포트는 열려 있으면 안 됩니다"
    else:
        # 8888/TCP 이 corp_cidr로만 허용되어야 함
        found = False
        for perm in all_ingress:
            if perm.get("IpProtocol") in ("tcp","-1"):
                from_p = perm.get("FromPort")
                to_p = perm.get("ToPort")
                if from_p is None or to_p is None:
                    continue
                if from_p <= 8888 <= to_p:
                    cidrs = [r.get("CidrIp") for r in perm.get("IpRanges",[]) if r.get("CidrIp")]
                    found = any(c == cfg.corp_cidr for c in cidrs)
                    if found:
                        break
        assert found, f"8888/TCP は {cfg.corp_cidr} のみに限定してください"

@pytest.mark.order(5)
def test_ebs_volumes_shape():
    instance_id = find_instance_id(ec2, cfg)
    inst = get_instance(ec2, instance_id)
    vols = get_attached_volumes(ec2, instance_id)

    # 루트와 데이터 볼륨을 장치명으로 구분 (/dev/xvda, /dev/xvdb 등)
    # EC2 API에서는 볼륨에 장치명이 직접 없을 수 있어, attachment 정보에서 장치명을 확인
    root_ok = False
    data_ok = (cfg.data_size == 0)  # 데이터 볼륨 미사용이면 True로 시작

    for v in vols:
        attachments = v.get("Attachments", [])
        for a in attachments:
            if a["InstanceId"] != instance_id:
                continue
            dev = a.get("Device")
            if dev in ("/dev/xvda","/dev/sda1"):
                # 루트 볼륨 체크
                assert v["VolumeType"] == "gp3"
                assert int(v["Size"]) >= int(cfg.root_size)
                # IOPS/Throughput는 gp3에서만 유효
                if "Iops" in v:
                    assert int(v["Iops"]) >= int(cfg.root_iops)
                if "Throughput" in v:
                    assert int(v["Throughput"]) >= int(cfg.root_throughput)
                root_ok = True
            elif dev in ("/dev/xvdb","/dev/sdb","/dev/nvme1n1"):
                # 데이터 볼륨 체크
                if cfg.data_size > 0:
                    assert int(v["Size"]) >= int(cfg.data_size)
                    data_ok = True

    assert root_ok, "루트 볼륨을 찾지 못했거나 조건을 만족하지 못했습니다"
    assert data_ok, "데이터 볼륨 조건을 만족하지 못했습니다 (config.yml 확인)"

@pytest.mark.order(6)
@pytest.mark.skipif(not cfg.run_ssm_command_test, reason="config.run_ssm_command_test=false")
def test_ssm_run_command_echo():
    """옵션: SSM 명령 실행 테스트 (에이전트/권한/엔드포인트 정상 여부 점검)"""
    instance_id = find_instance_id(ec2, cfg)
    # send_command 実行
    resp = ssm.send_command(
        InstanceIds=[instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": ["echo hello-dlami"]},
    )
    cmd_id = resp["Command"]["CommandId"]

    # 簡易ポーリング
    for _ in range(30):
        time.sleep(2)
        out = ssm.get_command_invocation(CommandId=cmd_id, InstanceId=instance_id)
        status = out["Status"]
        if status in ("Success","Cancelled","Failed","TimedOut"):
            assert status == "Success", f"SSM RunCommand 실패: {status}"
            assert "hello-dlami" in (out.get("StandardOutputContent") or "")
            return
    raise AssertionError("SSM RunCommand 결과를 받지 못했습니다 (타임아웃)")
