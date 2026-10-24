import copy
import json
from pathlib import Path
import pytest
from cll.consensus import freeze_manifest, promote_consensus, validate_consensus_manifest, ConsensusError
from cll.models import CLLConfig
from cll.publish import build_publish_pages, PublishError, _publisher_from_env
from cll.store import load_lessons
from cll.config import load_config


@pytest.fixture
def setup(tmp_path):
    config = CLLConfig.from_dict({'tenant_id': 'acme', 'default_function': 'eng', 'repo_id': 'app'}, str(tmp_path))
    (tmp_path / 'evidence.txt').write_text('verified outcome')
    manifest = {'sprint': 'cycle-1', 'evidence_files': {'evidence.txt': ''}, 'learning_closeout': {
        'work_order_ids': ['WORK-1'], 'lesson_candidates': [{
            'candidate_id': 'candidate-1', 'lesson': 'Verify each acceptance criterion against executable evidence.',
            'lesson_class': 'verification', 'scope': {'repo': 'app', 'paths': ['src/**']},
            'evidence_refs': ['evidence.txt'], 'triggers_on': ['verification'],
            'disposition': {'kind': 'new', 'related_lesson_ids': [], 'note': 'new evidence'},
        }]}}
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest))
    freeze_manifest(str(path))
    manifest = json.loads(path.read_text())
    report = manifest['learning_closeout']
    report['reviews'] = [{'review_id': f'review-{i}', 'model_system_id': f'system-{i}',
        'session_id': f'session-{i}', 'lesson_candidates_affirmed': True, 'evidence_refs': ['evidence.txt'], 'verdict': 'APPROVED', 'evidence_digest': report['evidence_digest'],
        'learning_payload_digest': report['learning_payload_digest']} for i in range(3)]
    path.write_text(json.dumps(manifest))
    return config, path, manifest


class Publisher:
    def __init__(self, config, corrupt=False):
        self.config = config
        self.corrupt = corrupt
        self.writes = []
    def verify_identity(self, expected):
        return {'client_name': expected, 'scopes': ['read', 'write']}
    def put_page(self, slug, content):
        self.writes.append(slug)
    def delete_page(self, slug):
        pass
    def get_page(self, slug):
        import hashlib
        from cll.consensus import canonical_json
        page = next(x for x in build_publish_pages(self.config, kind='lessons')[0] if x.slug == slug)
        return {'slug': slug, 'source_id': 'wrong' if self.corrupt else page.target_source,
                'content': page.content, 'frontmatter': {'cll_item_id': page.item_id,
                'source_record_hash': hashlib.sha256(canonical_json(page.record)).hexdigest()}}


def test_promote_and_retry_has_one_lesson_and_verified_receipt(setup):
    config, path, _ = setup
    publisher = Publisher(config)
    result = promote_consensus(config, manifest_path=str(path), publisher=publisher)
    assert result['status'] == 'PUBLISHED'
    assert result['work_order_ids'] == ['WORK-1']
    assert len(result['gbrain_readbacks']) == 1
    retry = promote_consensus(config, manifest_path=str(path), publisher=publisher)
    assert retry['status'] == 'PUBLISHED'
    assert len(load_lessons(config.data_root)) == 1
    assert len(publisher.writes) == 1


@pytest.mark.parametrize('field', ['model_system_id', 'session_id', 'review_id'])
def test_duplicate_review_identity_blocks(setup, field):
    _, _, manifest = setup
    reviews = manifest['learning_closeout']['reviews']
    reviews[1][field] = reviews[0][field]
    with pytest.raises(ConsensusError):
        validate_consensus_manifest(manifest)


@pytest.mark.parametrize('verdict', ['approved', 'APPROVED_WITH_CONDITIONS', 'BLOCKED'])
def test_only_exact_approval_counts(setup, verdict):
    _, _, manifest = setup
    manifest['learning_closeout']['reviews'][0]['verdict'] = verdict
    with pytest.raises(ConsensusError):
        validate_consensus_manifest(manifest)


def test_changed_payload_invalidates_reviews(setup):
    _, _, manifest = setup
    manifest['learning_closeout']['lesson_candidates'][0]['lesson'] += ' Changed.'
    with pytest.raises(ConsensusError, match='digest'):
        validate_consensus_manifest(manifest)


def test_changed_evidence_blocks_before_writes(setup):
    config, path, _ = setup
    (path.parent / 'evidence.txt').write_text('changed')
    with pytest.raises(ConsensusError, match='evidence changed'):
        promote_consensus(config, manifest_path=str(path), dry_run=True)
    assert load_lessons(config.data_root) == []


def test_refreeze_clears_all_reviews(setup):
    _, path, _ = setup
    freeze_manifest(str(path))
    assert json.loads(path.read_text())['learning_closeout']['reviews'] == []


def test_readback_failure_never_creates_green_receipt(setup):
    config, path, _ = setup
    result = promote_consensus(config, manifest_path=str(path), publisher=Publisher(config, True))
    assert result['status'] == 'BLOCKED'
    assert json.loads(Path(result['receipt']).read_text())['status'] == 'BLOCKED'


def test_missing_explicit_configuration_never_falls_back(tmp_path):
    with pytest.raises(ValueError, match='does not exist'):
        load_config(tmp_path / 'missing.yaml')


def test_loopback_publisher_uses_no_bearer(monkeypatch):
    monkeypatch.setenv('GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER', 'must-not-be-used')
    publisher = _publisher_from_env('curator', mcp_url='http://127.0.0.1:8877/mcp', token_env='GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER')
    assert publisher.token == ''


def test_insecure_remote_publisher_refused():
    with pytest.raises(PublishError):
        _publisher_from_env('curator', mcp_url='http://brain.invalid/mcp', token_env='UNSET')


def test_readback_content_must_match_even_with_correct_record_hash(setup):
    config, path, _ = setup
    class AlteredPublisher(Publisher):
        def get_page(self, slug):
            result = super().get_page(slug)
            result['content'] = 'different guidance'
            return result
    result = promote_consensus(config, manifest_path=str(path), publisher=AlteredPublisher(config))
    assert result['status'] == 'BLOCKED'


def test_missing_evidence_target_is_not_a_green_dry_run(setup):
    config, path, _ = setup
    (path.parent / 'evidence.txt').unlink()
    with pytest.raises(ConsensusError):
        promote_consensus(config, manifest_path=str(path), dry_run=True)


def test_superseded_guidance_is_not_retrieved_or_published(setup):
    from dataclasses import replace
    from cll.store import save_lesson
    from cll.retrieve import retrieve_lessons
    config, path, _ = setup
    promote_consensus(config, manifest_path=str(path), publisher=Publisher(config))
    old = load_lessons(config.data_root)[0]
    current = replace(old, lesson_id='lesson_0002', lesson='Use the revised verification procedure.', supersedes=[old.lesson_id])
    save_lesson(config.data_root, current)
    assert [x.lesson_id for x in retrieve_lessons(config, paths=['src/api'], tags=['verification'])] == ['lesson_0002']
    assert [x.item_id for x in build_publish_pages(config, kind='lessons')[0]] == ['lesson_0002']


def test_cyclic_lineage_fails_closed(setup):
    from dataclasses import replace
    from cll.store import save_lesson
    from cll.retrieve import retrieve_lessons
    config, path, _ = setup
    promote_consensus(config, manifest_path=str(path), publisher=Publisher(config))
    old = load_lessons(config.data_root)[0]
    save_lesson(config.data_root, replace(old, supersedes=['lesson_0002']))
    save_lesson(config.data_root, replace(old, lesson_id='lesson_0002', supersedes=[old.lesson_id]))
    with pytest.raises(ValueError, match='lifecycle'):
        retrieve_lessons(config, paths=['src/api'], tags=['verification'])


def test_real_publisher_checks_actor_and_source_before_write(monkeypatch):
    from cll.publish import McpHttpPublisher, _verify_source
    p = McpHttpPublisher(url='http://127.0.0.1:8878/mcp', token='')
    monkeypatch.setattr(p, '_call_tool', lambda *a: {'actor_id': 'curator', 'client_name': 'shared-workload',
                                                  'source_id': 'engineering', 'scopes': ['read', 'write']})
    p.verify_identity('curator')
    _verify_source(p, 'engineering')
    with pytest.raises(PublishError):
        _verify_source(p, 'another-source')
    with pytest.raises(PublishError):
        p.verify_identity('different-actor')


def test_curated_sources_select_their_own_proxy_without_model_logins(monkeypatch):
    monkeypatch.setenv('GBRAIN_MCP_URL', 'http://127.0.0.1:8877/mcp')
    monkeypatch.setenv('GBRAIN_MCP_URL_acme_ops_curator', 'http://127.0.0.1:8879/mcp')
    publisher = _publisher_from_env('acme-ops-curator', mcp_url=None, token_env='UNSET')
    assert publisher.url == 'http://127.0.0.1:8879/mcp'
    assert publisher.token == ''
