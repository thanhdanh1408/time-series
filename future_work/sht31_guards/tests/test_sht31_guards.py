import math
import pytest
from lab.sht31_guards import GuardConfig, GuardStream


def row(seq, value=30, boot='a', **changes):
    return {'id': seq, 'device_id': 'esp32_sht31_01', 'boot_id': boot,
        'sequence_number': seq, 'uptime_ms': seq * 2000,
        'sample_interval_ms': 2000, 'temperature_c': value, 'sensor_status': 'ok', **changes}


def test_full_elapsed_time_and_tolerance_are_required_for_frozen():
    stream = GuardStream(GuardConfig(30, frozen_seconds=20))
    for seq in range(1, 11):
        assert stream.process(row(seq))['frozen']['label'] is None
    assert stream.process(row(11))['frozen']['label'] == 1
    assert stream.process(row(12, 30.02))['frozen']['label'] == 0


def test_natural_twelve_second_plateau_does_not_trigger_twenty_second_rule():
    stream = GuardStream(GuardConfig(30, frozen_seconds=20))
    labels = [stream.process(row(i + 1, value))['frozen']['label']
              for i, value in enumerate([29.9, 29.95] + [30] * 7 + [30.01, 30.02, 30.03])]
    assert 1 not in labels


@pytest.mark.parametrize('change', [
    {'sequence_number': 20, 'uptime_ms': 40000},
    {'boot_id': 'b', 'sequence_number': 1, 'uptime_ms': 2000},
    {'uptime_ms': 100000},
    {'sample_interval_ms': 4000},
])
def test_gap_reboot_time_gap_or_rate_change_resets_both_checks(change):
    stream = GuardStream(GuardConfig(29, frozen_seconds=4, ewma_warmup_samples=2))
    for seq in range(1, 12):
        stream.process(row(seq))
    result = stream.process(row(12, **change))
    assert result['frozen']['label'] is None
    assert result['ewma']['label'] is None


def test_duplicates_and_old_packets_do_not_accumulate_or_erase_context():
    stream = GuardStream(GuardConfig(30, frozen_seconds=4))
    stream.process(row(1))
    stream.process(row(2))
    for _ in range(20):
        assert stream.process(row(2))['state'] == 'ignored_duplicate_or_out_of_order'
    assert stream.process(row(1))['state'] == 'ignored_duplicate_or_out_of_order'
    assert stream.process(row(3))['frozen']['label'] == 1


@pytest.mark.parametrize('value', [None, math.nan, math.inf])
def test_invalid_measurement_never_becomes_zero_or_normal(value):
    stream = GuardStream(GuardConfig(30))
    stream.process(row(1))
    assert stream.process(row(2, value)) == {'state': 'sensor_error', 'frozen': None, 'ewma': None}
    assert stream.process(row(3))['frozen']['label'] is None


def test_sensor_error_and_other_device_do_not_create_alerts():
    stream = GuardStream(GuardConfig(30))
    assert stream.process(row(1, sensor_status='read_error'))['state'] == 'sensor_error'
    assert stream.process(row(2, device_id='other'))['state'] == 'unsupported_device'


def test_ewma_signed_deviation_persistence_and_no_reference_adaptation():
    config = GuardConfig(30, ewma_lambda=1, ewma_limit_c=.2,
                         ewma_persistence=3, ewma_warmup_samples=1)
    stream = GuardStream(config)
    assert stream.process(row(1, 31))['ewma']['label'] == 0
    assert stream.process(row(2, 31))['ewma']['label'] == 0
    assert stream.process(row(3, 31))['ewma']['label'] == 1
    assert stream.process(row(4, 29))['ewma']['label'] == 0
    assert stream.process(row(5, 29))['ewma']['label'] == 0
    assert stream.process(row(6, 29))['ewma']['label'] == 1
    assert stream.process(row(7, 30))['ewma']['label'] == 0
    assert config.reference_c == 30


def test_replaying_identical_history_reconstructs_identical_guard_state():
    config = GuardConfig(30, frozen_seconds=10)
    history = [row(i, 30 + .01 * (i % 3)) for i in range(1, 31)]
    original, restored = GuardStream(config), GuardStream(config)
    for item in history:
        original.process(item)
        restored.process(item)
    assert original.process(row(31)) == restored.process(row(31))


@pytest.mark.parametrize('changes', [
    {'ewma_lambda': 0}, {'ewma_limit_c': 0}, {'reference_c': math.nan},
    {'frozen_seconds': 0}, {'frozen_epsilon_c': -1}, {'ewma_persistence': True},
])
def test_invalid_configuration_is_rejected(changes):
    with pytest.raises(ValueError):
        GuardConfig(**{'reference_c': 30, **changes})
