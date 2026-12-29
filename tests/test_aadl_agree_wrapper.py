import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Adjust imports if your module is named AADL_Objects instead of AADL_Components
from src.aadl_agree_wrapper.AADL_Objects import (
    Binding,
    Bus,
    BusType,
    Component,
    Connection,
    DAL,
    Device,
    DeviceType,
    Port,
    PortDirection,
    Process,
    Processor,
    SchedulingProtocol,
    System,
)
from src.aadl_agree_wrapper.AGREE_Annex import AgreeContract, ClauseKind, ContractClause
from src.aadl_agree_wrapper.ProcessEngine import (
    AadlEmitter,
    AgreeRunner,
    ArchetypeBundle,
    ArchetypeTemplate,
    ComMonArchetype,
    CompositionalProofResult,
    FeedSpec,
    SimplexArchetype,
    TimingSpec,
    TmrVoterArchetype,
    VerificationGateError,
    default_agree_output_parser,
    run_plane2_gate,
)


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture
def sample_ports():
    return {
        "out_f64": Port(name="cmd_out", direction=PortDirection.OUT, data_type="Float64"),
        "in_f64": Port(name="cmd_in", direction=PortDirection.IN, data_type="Float64"),
        "inout_f64": Port(name="bus_io", direction=PortDirection.IN_OUT, data_type="Float64"),
        "in_i32": Port(name="int_in", direction=PortDirection.IN, data_type="Int32"),
    }


@pytest.fixture
def processors():
    return {
        "safety": Processor(
            name="Safety_Core",
            dal_level=DAL.A,
            is_verified=True,
            clock_mhz=400.0,
            scheduling_protocol=SchedulingProtocol.RMS,
            owns_actuators=True,
        ),
        "adv": Processor(
            name="ML_Coprocessor",
            dal_level=DAL.D,
            is_verified=False,
            clock_mhz=1200.0,
            scheduling_protocol=SchedulingProtocol.ARINC653,
            owns_actuators=False,
        ),
        "mon": Processor(
            name="Monitor_Core",
            dal_level=DAL.A,
            is_verified=True,
            clock_mhz=200.0,
            scheduling_protocol=SchedulingProtocol.RMS,
            owns_actuators=False,
        ),
        "ch1": Processor(
            name="Ch1_Core",
            dal_level=DAL.A,
            is_verified=True,
            clock_mhz=168.0,
            scheduling_protocol=SchedulingProtocol.RMS,
            owns_actuators=False,
        ),
        "ch2": Processor(
            name="Ch2_Core",
            dal_level=DAL.A,
            is_verified=True,
            clock_mhz=168.0,
            scheduling_protocol=SchedulingProtocol.RMS,
            owns_actuators=False,
        ),
        "ch3": Processor(
            name="Ch3_Core",
            dal_level=DAL.A,
            is_verified=True,
            clock_mhz=168.0,
            scheduling_protocol=SchedulingProtocol.RMS,
            owns_actuators=False,
        ),
    }


@pytest.fixture
def timing_200hz():
    return TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.5)


@pytest.fixture
def sample_clause():
    return ContractClause(
        clause_id="G-SIMPLEX-01",
        kind=ClauseKind.GUARANTEE,
        description="Safety controller bounds output command",
        expression="abs(cmd_out) <= MAX_CMD",
        traces_to=["REQ-001"],
    )


# =============================================================================
# 1. AADL_Components.py Tests
# =============================================================================


class TestAadlComponents:
    def test_dal_ordering_and_from_string(self):
        assert DAL.A > DAL.B > DAL.C > DAL.D > DAL.E
        assert DAL.from_string("A") == DAL.A
        assert DAL.from_string("e") == DAL.E
        assert isinstance(DAL.A.failure_condition, str)
        assert len(DAL.A.failure_condition) > 0

    def test_component_is_abstract(self):
        with pytest.raises(TypeError):
            Component(name="Base", dal_level=DAL.C, is_verified=False)

    def test_connection_validation_valid(self, sample_ports):
        conn = Connection(
            name="c1",
            source=sample_ports["out_f64"],
            destination=sample_ports["in_f64"],
        )
        assert conn.name == "c1"

        # IN_OUT is permitted on both ends
        conn_io = Connection(
            name="c_io",
            source=sample_ports["inout_f64"],
            destination=sample_ports["inout_f64"],
        )
        assert conn_io.source == sample_ports["inout_f64"]

    def test_connection_validation_invalid_direction(self, sample_ports):
        with pytest.raises(ValueError):
            Connection(
                name="bad_src",
                source=sample_ports["in_f64"],
                destination=sample_ports["in_f64"],
            )

        with pytest.raises(ValueError):
            Connection(
                name="bad_dst",
                source=sample_ports["out_f64"],
                destination=sample_ports["out_f64"],
            )

    def test_connection_validation_type_mismatch(self, sample_ports):
        with pytest.raises(TypeError):
            Connection(
                name="bad_type",
                source=sample_ports["out_f64"],
                destination=sample_ports["in_i32"],
            )

    @pytest.mark.parametrize(
        "wcet,deadline,period",
        [
            (0.0, 5.0, 5.0),     # wcet <= 0
            (-1.0, 5.0, 5.0),    # negative wcet
            (6.0, 5.0, 5.0),     # wcet > deadline
            (2.0, 6.0, 5.0),     # deadline > period
        ],
    )
    def test_process_timing_validation_invalid(self, wcet, deadline, period):
        with pytest.raises(ValueError):
            Process(
                name="BadProc",
                dal_level=DAL.A,
                is_verified=False,
                period_ms=period,
                deadline_ms=deadline,
                wcet_ms=wcet,
            )

    def test_process_valid_and_binding(self, processors, sample_ports):
        proc = Process(
            name="Voter",
            dal_level=DAL.A,
            is_verified=True,
            period_ms=5.0,
            deadline_ms=4.0,
            wcet_ms=1.0,
            bound_processor=processors["safety"],
        )
        bus = Bus(name="CAN1", bus_type=BusType.CAN)
        conn = Connection(
            name="c1",
            source=sample_ports["out_f64"],
            destination=sample_ports["in_f64"],
        )

        # Valid bindings
        b_proc = Binding(source=proc, target=processors["safety"])
        b_conn = Binding(source=conn, target=bus)
        assert b_proc.target == processors["safety"]
        assert b_conn.target == bus

        # Invalid bindings
        with pytest.raises(TypeError):
            Binding(source=proc, target=bus)
        with pytest.raises(TypeError):
            Binding(source=conn, target=processors["safety"])

    def test_device_and_system_container(self, processors):
        imu = Device(
            name="IMU_Primary",
            dal_level=DAL.A,
            is_verified=True,
            device_type=DeviceType.SENSOR,
            rate_hz=200.0,
            trusted=True,
        )
        sys_obj = System(
            name="CoaxQuad_TRANSCEND_Demo",
            dal_level=DAL.A,
            is_verified=False,
            subcomponents=[processors["safety"], imu],
        )
        assert len(sys_obj.subcomponents) == 2
        assert sys_obj.connections == []
        assert sys_obj.buses == []
        assert sys_obj.bindings == []


# =============================================================================
# 2. AGREE_Annex.py Tests
# =============================================================================


class TestAgreeAnnex:
    def test_contract_clause_validation(self):
        with pytest.raises(ValueError):
            ContractClause("", ClauseKind.ASSUME, "desc", "expr")
        with pytest.raises(ValueError):
            ContractClause("A-1", ClauseKind.ASSUME, "", "expr")
        with pytest.raises(ValueError):
            ContractClause("A-1", ClauseKind.ASSUME, "desc", "")

        clause = ContractClause(
            clause_id="A-1",
            kind=ClauseKind.ASSUME,
            description="Valid input",
            expression={"op": "gte", "args": ["x", 0]},
            traces_to=["REQ-10"],
        )
        d = clause.to_dict()
        assert d["clause_id"] == "A-1"
        assert d["kind"] == "assume"

    def test_agree_contract_bucket_and_duplicate_validation(self, sample_clause):
        # Wrong bucket
        with pytest.raises(ValueError):
            AgreeContract(owner_id="Comp1", assumptions=[sample_clause])

        # Empty owner_id
        with pytest.raises(ValueError):
            AgreeContract(owner_id="")

        # Duplicate clause_id
        dup = ContractClause(
            clause_id="G-SIMPLEX-01",
            kind=ClauseKind.ASSUME,
            description="Duplicate ID",
            expression="x > 0",
        )
        with pytest.raises(ValueError):
            AgreeContract(owner_id="Comp1", assumptions=[dup], guarantees=[sample_clause])

    def test_agree_contract_queries_and_add_clause(self, sample_clause):
        untraced = ContractClause(
            clause_id="L-01",
            kind=ClauseKind.LEMMA,
            description="Helper lemma",
            expression="true",
            traces_to=[],
        )
        contract = AgreeContract(owner_id="Simplex", guarantees=[sample_clause])
        contract.add_clause(untraced)

        assert len(contract.all_clauses) == 2
        assert contract.get_clause("G-SIMPLEX-01") == sample_clause
        assert contract.get_clause("DOES-NOT-EXIST") is None
        assert contract.untraced_clauses() == [untraced]
        assert contract.clauses_for_requirement("REQ-001") == [sample_clause]
        assert isinstance(contract.to_dict(), dict)


# =============================================================================
# 3. ProcessEngine.py — Specs & Archetypes Tests
# =============================================================================


class TestSpecsAndArchetypes:
    def test_timing_spec_validation(self):
        with pytest.raises(ValueError):
            TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=6.0)
        ts = TimingSpec(period_ms=10.0, deadline_ms=8.0, wcet_ms=2.0)
        assert ts.wcet_ms == 2.0

    def test_feed_spec_validation(self):
        with pytest.raises(ValueError):
            FeedSpec(name="", data_type="Float64")
        with pytest.raises(ValueError):
            FeedSpec(name="f1", data_type="Float64", bound_min=10.0, bound_max=5.0)
        fs = FeedSpec(name="gps", data_type="Float64", bound_min=-180.0, bound_max=180.0)
        assert fs.name == "gps"

    def test_archetype_template_is_abstract(self):
        with pytest.raises(TypeError):
            ArchetypeTemplate(name="T", id_prefix="P", traces_to=[])

    def test_simplex_archetype_build_and_apply(self, processors, timing_200hz):
        arch = SimplexArchetype(
            name="AttitudeSimplex",
            id_prefix="SIM",
            traces_to=["REQ-SIM-01"],
            state_type="AttitudeState",
            command_type="MotorCmd",
            envelope_bounds={"roll": (-0.5, 0.5), "pitch": (-0.5, 0.5)},
            command_delta_max=1.0,
            timing=timing_200hz,
            advanced_timing=timing_200hz,
            safety_processor=processors["safety"],
            advanced_processor=processors["adv"],
            safety_dal=DAL.A,
            advanced_dal=DAL.D,
        )
        bundle = arch.build()
        assert isinstance(bundle, ArchetypeBundle)
        assert len(bundle.components) > 0
        assert len(bundle.contracts) > 0

        sys_obj = System(name="UAV", dal_level=DAL.A, is_verified=False)
        bundle.apply_to(sys_obj)
        assert len(sys_obj.subcomponents) == len(bundle.components)
        assert len(sys_obj.bindings) == len(bundle.bindings)

    def test_simplex_archetype_hw_isolation_rejected(self, processors, timing_200hz):
        # Safety processor does not own actuators -> should fail when enforce_hw_isolation=True
        with pytest.raises(ValueError):
            SimplexArchetype(
                name="BadSimplex",
                id_prefix="SIM",
                traces_to=[],
                state_type="S",
                command_type="C",
                envelope_bounds={"x": (-1.0, 1.0)},
                command_delta_max=0.5,
                timing=timing_200hz,
                advanced_timing=timing_200hz,
                safety_processor=processors["adv"],      # owns_actuators=False
                advanced_processor=processors["safety"], # owns_actuators=True
            )

    def test_common_archetype_distinct_processors(self, processors, timing_200hz):
        arch = ComMonArchetype(
            name="ComMon",
            id_prefix="CM",
            traces_to=["REQ-CM-01"],
            state_type="S",
            command_type="C",
            max_abs_cmd=10.0,
            max_disagreement=0.5,
            command_timing=timing_200hz,
            monitor_timing=timing_200hz,
            command_processor=processors["safety"],
            monitor_processor=processors["mon"],
        )
        bundle = arch.build()
        assert len(bundle.components) > 0

        # Same processor should fail validation
        with pytest.raises(ValueError):
            ComMonArchetype(
                name="BadComMon",
                id_prefix="CM",
                traces_to=[],
                state_type="S",
                command_type="C",
                max_abs_cmd=10.0,
                max_disagreement=0.5,
                command_timing=timing_200hz,
                monitor_timing=timing_200hz,
                command_processor=processors["safety"],
                monitor_processor=processors["safety"],
            )

    def test_tmr_voter_archetype_validation_and_build(self, processors, timing_200hz):
        feeds = [
            FeedSpec("imu1", "Float64", -10.0, 10.0),
            FeedSpec("imu2", "Float64", -10.0, 10.0),
            FeedSpec("imu3", "Float64", -10.0, 10.0),
        ]
        ch_procs = [processors["ch1"], processors["ch2"], processors["ch3"]]

        arch = TmrVoterArchetype(
            name="ImuVoter",
            id_prefix="TMR",
            traces_to=["REQ-TMR-01"],
            feeds=feeds,
            output_type="Float64",
            max_skew=0.1,
            channel_timing=timing_200hz,
            voter_timing=timing_200hz,
            channel_processors=ch_procs,
            voter_processor=processors["safety"],
        )
        bundle = arch.build()
        assert len(bundle.components) > 0

        # Wrong feed count (must be 3)
        with pytest.raises(ValueError):
            TmrVoterArchetype(
                name="BadVoter",
                id_prefix="TMR",
                traces_to=[],
                feeds=feeds[:2],
                output_type="Float64",
                max_skew=0.1,
                channel_timing=timing_200hz,
                voter_timing=timing_200hz,
                channel_processors=ch_procs,
                voter_processor=processors["safety"],
            )

        # Duplicate channel processors
        with pytest.raises(ValueError):
            TmrVoterArchetype(
                name="BadVoterProcs",
                id_prefix="TMR",
                traces_to=[],
                feeds=feeds,
                output_type="Float64",
                max_skew=0.1,
                channel_timing=timing_200hz,
                voter_timing=timing_200hz,
                channel_processors=[processors["ch1"], processors["ch1"], processors["ch3"]],
                voter_processor=processors["safety"],
            )


# =============================================================================
# 4. ProcessEngine.py — Emitter, AgreeRunner & Gate Tests
# =============================================================================


class TestEmitterRunnerAndGate:
    def test_aadl_emitter_deterministic(self, processors, timing_200hz, tmp_path: Path):
        arch = SimplexArchetype(
            name="AttitudeSimplex",
            id_prefix="SIM",
            traces_to=["REQ-1"],
            state_type="State",
            command_type="Cmd",
            envelope_bounds={"roll": (-1.0, 1.0)},
            command_delta_max=0.2,
            timing=timing_200hz,
            advanced_timing=timing_200hz,
            safety_processor=processors["safety"],
            advanced_processor=processors["adv"],
        )
        sys_obj = System(name="CoaxQuad", dal_level=DAL.A, is_verified=False)
        arch.build().apply_to(sys_obj)

        emitter = AadlEmitter()
        out1 = emitter.emit(sys_obj)
        out2 = emitter.emit(sys_obj)
        assert out1 == out2
        assert "annex agree" in out1.lower()

        written_files = emitter.emit_files(sys_obj, tmp_path)
        assert len(written_files) > 0
        assert all(p.exists() for p in written_files)

    def test_proof_result_and_plane2_gate(self):
        passed_res = CompositionalProofResult(
            passed=True,
            proved_clauses=["G-1"],
            return_code=0,
        )
        passed_res.assert_passed()  # should not raise

        out = run_plane2_gate(passed_res, lambda: "SPARK_GENERATED")
        assert out == "SPARK_GENERATED"

        failed_res = CompositionalProofResult(passed=False, failed_clauses=["G-1"])
        with pytest.raises(VerificationGateError) as exc_info:
            failed_res.assert_passed()
        assert exc_info.value.result is failed_res

        called = {"flag": False}

        def plane2_action():
            called["flag"] = True
            return "SHOULD_NOT_RUN"

        with pytest.raises(VerificationGateError):
            run_plane2_gate(failed_res, plane2_action)
        assert called["flag"] is False

    @patch("subprocess.run")
    def test_agree_runner_verify_files_mocked(self, mock_run: MagicMock, tmp_path: Path):
        aadl_file = tmp_path / "sys.aadl"
        aadl_file.write_text("package test\npublic\nend test;\n", encoding="utf-8")

        fake_osate = tmp_path / "osate"
        fake_osate.write_text("#!/bin/sh\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=[str(fake_osate)],
            returncode=0,
            stdout=b"G-SIMPLEX-01 ... Valid\n",
            stderr=b"",
        )

        runner = AgreeRunner(
            osate_executable=fake_osate,
            output_parser=lambda stdout: (["G-SIMPLEX-01"], [], []),
        )
        result = runner.verify_files(
            aadl_files=[aadl_file],
            target_impl="CoaxQuad.impl",
            expected_clauses=["G-SIMPLEX-01"],
        )

        assert result.passed is True
        assert "G-SIMPLEX-01" in result.proved_clauses
        assert len(result.artifact_hashes) > 0
        mock_run.assert_called_once()

    def test_default_agree_output_parser_smoke(self):
        proved, failed, cex = default_agree_output_parser("")
        assert isinstance(proved, list)
        assert isinstance(failed, list)
        assert isinstance(cex, list)
