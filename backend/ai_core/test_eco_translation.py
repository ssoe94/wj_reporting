from datetime import datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from injection.eco_translation import (
    BATCH, CURSOR, SHANGHAI_TZ, attach_translations, catch_up, enqueue,
)
from injection.models import EcoDetail, EcoPartSpec, EngineeringChangeOrder, UserProfile
from quality.action_result_translation import PROMPT_VERSION, SCHEMA_VERSION
from quality.models import QualityActionResultTranslation

from .model_registry import SUPPORTED_AI_WORKER_VERSION
from .models import AiJob


@override_settings(AI_WORKER_TOKEN='isolated-eco-translation-test')
class EcoTranslationTests(TestCase):
    def setUp(self):
        cache.delete(CURSOR)
        self.addCleanup(cache.delete, CURSOR)
        self.eco = EngineeringChangeOrder.objects.create(
            eco_no='EC-7', change_details='更换 AAN1 → AAN2 2ea', change_reason='한국어',
            customer='客户甲', eco_model='65UM',
        )
        self.part = EcoPartSpec.objects.create(part_no='AAN1', description='底座')
        self.row = EcoDetail.objects.create(
            eco_header=self.eco, eco_part_spec=self.part, change_details=self.eco.change_details,
        )
        self.reader = APIClient()
        self.editor = User.objects.create(username='eco-editor', is_staff=True)
        self.reader.force_authenticate(user=self.editor)
        self.worker = APIClient()
        self.worker.credentials(HTTP_X_AI_WORKER_TOKEN='isolated-eco-translation-test')
        self.url = f'/api/ecos/{self.eco.pk}/'
        self.translate = self.url + 'translate/'

    def claim(self):
        response = self.worker.post('/api/ai/jobs/claim/', {
            'worker_name': 'test-worker', 'worker_version': SUPPORTED_AI_WORKER_VERSION,
            'available_model_ids': ['qwen38'], 'job_types': [AiJob.JOB_TYPE_QUALITY_TRANSLATION],
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data['jobs'][0]

    def complete(self, job, text='AAN1 → AAN2 2ea 교체', **overrides):
        result = {'language': 'ko', 'source': 'local_qwen38_translation', 'schema_version': SCHEMA_VERSION,
                  'translation': text, 'source_sha256': job['scope']['source_sha256'], 'llm_fallback': False}
        return self.worker.post(f"/api/ai/jobs/{job['id']}/complete/", {
            'worker_name': 'test-worker', 'claim_timestamp': job['claimed_at'], 'model_name': 'Qwen3.8-27B-4bit',
            'prompt_version': PROMPT_VERSION, 'result_payload': {**result, **overrides},
        }, format='json')

    def test_display_only_round_trip_one_job_for_header_and_part(self):
        original = self.reader.get(self.url + 'editor/').json()
        ko_url = self.url + 'editor/?lang=ko'
        preview = self.reader.get(ko_url).json()
        self.assertEqual(preview['header']['translations']['change_details']['status'], 'pending')
        self.assertFalse(AiJob.objects.exists())
        self.assertEqual(self.reader.post(self.translate, {}, format='json').data['created_count'], 1)
        self.assertEqual(enqueue(self.eco.pk), 0)
        job = self.claim()
        self.assertEqual(job['scope']['report_id'], self.eco.pk)
        self.assertEqual(job['input_payload']['report_id'], self.eco.pk)
        self.assertNotIn('report_id', AiJob.objects.get().scope)
        # Exercise the actual deployed handler and JSON contract. Only the
        # local generation is simulated, without a network or model connection.
        with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[2]), *sys.path]):
            from local_worker.job_handlers.quality_action_result_translation import handle
        llm = Mock()
        llm.structured_analysis.return_value = {'translation': 'AAN1 → AAN2 2ea 교체'}
        result, prompt = handle(job, llm, 'Qwen3.8-27B-4bit')
        self.assertEqual(llm.structured_analysis.call_args.args[1], {'source': self.eco.change_details})
        self.assertEqual(prompt, PROMPT_VERSION)
        response = self.complete(job, **result)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['result_payload']['accepted_translation'])
        self.assertFalse(QualityActionResultTranslation.objects.exists())
        self.assertEqual(enqueue(self.eco.pk), 0)
        ko = self.reader.get(ko_url).json()
        self.assertEqual(ko['version'], original['version'])
        self.assertEqual(ko['header']['change_details'], self.eco.change_details)
        self.assertEqual(ko['details'][0]['change_details'], self.row.change_details)
        translated = ko['header']['translations']['change_details']
        self.assertEqual(translated['text'], 'AAN1 → AAN2 2ea 교체')
        self.assertEqual(ko['details'][0]['translations']['change_details'], translated)
        self.assertEqual(self.reader.get(self.url + 'editor/').json(), original)
        self.assertNotIn('translations', self.reader.get('/api/ecos/unified-search/?lang=zh').json()['results'][0])
        listed = self.reader.get('/api/ecos/unified-search/?lang=ko').json()['results'][0]
        self.assertEqual(listed['translations'], {'change_details': translated})
        self.assertEqual(listed['customer'], '客户甲')
        self.assertEqual(listed['change_details'], self.eco.change_details)
        self.eco.change_details = '变更图纸'
        self.eco.save()
        ko = self.reader.get(ko_url).json()
        self.assertEqual(ko['header']['translations']['change_details']['text'], '')
        self.assertEqual(ko['details'][0]['translations']['change_details'], translated)

    def test_reject_changed_identifiers_quantities_and_untrusted_or_late_results(self):
        enqueue(self.eco.pk)
        job = self.claim()
        for bad in ['AAN2 → AAN1 2ea 교체', 'AAN1 → AAN2 3ea 교체', 'AAN1 → AAN2 2ea 교체 완료']:
            self.assertEqual(self.complete(job, bad).status_code, 400)
        for bad in [{'source_sha256': 'wrong'}, {'language': 'zh'}, {'llm_fallback': True}]:
            self.assertEqual(self.complete(job, **bad).status_code, 400)
        self.eco.delete()
        result = self.complete(job).data['result_payload']
        self.assertFalse(result['accepted_translation'])
        self.assertNotIn('translation', result)

    def test_server_sources_only_and_permission_boundary(self):
        self.assertEqual(self.reader.post(self.translate, {'source_text': 'payload'}, format='json').status_code, 400)
        viewer = User.objects.create(username='read')
        UserProfile.objects.update_or_create(user=viewer, defaults={'can_view_development': True})
        self.reader.force_authenticate(user=User.objects.get(pk=viewer.pk))
        self.assertEqual(self.reader.post(self.translate, {}, format='json').status_code, 403)
        self.assertFalse(AiJob.objects.exists())
        enqueue(self.eco.pk)
        job = AiJob.objects.get()
        self.assertEqual(self.reader.get(f'/api/ai/jobs/{job.pk}/').status_code, 404)
        self.assertEqual(self.reader.get('/api/ai/jobs/').data['results'], [])
        UserProfile.objects.filter(user=viewer).update(can_view_development=False)
        self.reader.force_authenticate(user=User.objects.get(pk=viewer.pk))
        self.assertEqual(self.reader.get(self.url + 'editor/?lang=ko').status_code, 403)
        self.assertEqual(self.reader.get('/api/ecos/unified-search/?lang=ko').status_code, 403)
        self.assertIn(APIClient().post(self.translate, {}, format='json').status_code, (401, 403))

    def test_saves_queue_only_after_commit_without_posted_translations(self):
        data = {'id': None, 'version': None, 'removed_ids': [],
                'header': {'eco_no': 'EC-8', 'change_reason': '客户要求', 'storage_action': '库存先用',
                           'applicable_work_order': '下一批', 'change_details': '尺寸调整'},
                'details': [{'id': None, 'part_id': self.part.pk, 'part_no': self.part.part_no,
                             'change_details': '减少 0.1mm', 'status': 'OPEN'}]}
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                self.assertEqual(self.reader.post('/api/ecos/save/', data, format='json').status_code, 201)
                transaction.set_rollback(True)
        self.assertFalse(AiJob.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.reader.post('/api/ecos/save/', data, format='json').status_code, 201)
            self.assertFalse(AiJob.objects.exists())
        self.assertEqual(AiJob.objects.count(), 5)
        data['header']['translations'] = {}
        self.assertEqual(self.reader.post('/api/ecos/save/', data, format='json').status_code, 400)

    def test_failure_cooldown_manual_retry_and_no_quality_publication(self):
        enqueue(self.eco.pk)
        job = self.claim()
        with patch('quality.action_result_translation.record_translation_failure') as quality_failed:
            response = self.worker.post(f"/api/ai/jobs/{job['id']}/fail/", {
                'worker_name': 'test-worker', 'claim_timestamp': job['claimed_at'], 'error_message': 'test',
            }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        quality_failed.assert_not_called()
        record = self.reader.get(self.url + 'editor/?lang=ko').json()['header']
        self.assertEqual(record['translations']['change_details']['status'], 'failed')
        self.assertEqual(self.reader.post(self.translate, {}, format='json').data['created_count'], 0)
        AiJob.objects.update(updated_at=timezone.now() - timedelta(minutes=2))
        self.assertEqual(self.reader.post(self.translate, {}, format='json').data['created_count'], 1)
        self.assertEqual(self.reader.post(self.translate, {}, format='json').data['created_count'], 0)

    def test_bounded_sweep_and_read_cost(self):
        now = datetime(2026, 12, 25, 6, tzinfo=SHANGHAI_TZ)
        self.eco.note = '变更' * 3001
        self.eco.save()
        self.assertEqual(enqueue(self.eco.pk), 1)
        EngineeringChangeOrder.objects.bulk_create([
            EngineeringChangeOrder(eco_no=f'OLD-{i}', change_details='图纸更新') for i in range(2 * BATCH)
        ])
        self.assertEqual(catch_up(now=now - timedelta(seconds=1)), 0)
        self.assertEqual(catch_up(now=now), BATCH - 1)
        self.assertEqual(catch_up(now=now), 0)
        records = list(EngineeringChangeOrder.objects.order_by('pk').values('id', 'change_details', 'note'))
        with self.assertNumQueries(1):
            attach_translations(records)
        self.assertEqual(records[0]['translations']['note']['status'], 'failed')
        self.assertEqual(AiJob.objects.count(), BATCH)

    def test_manual_priority_reuses_exact_pending_work_and_leaves_quality_intact(self):
        enqueue(self.eco.pk, reason='daily_catch_up')
        old = AiJob.objects.get()
        other = AiJob.objects.create(job_type=AiJob.JOB_TYPE_QUALITY_TRANSLATION, scope={
            'trigger': 'quality_action_result_translation', 'report_id': self.eco.pk,
            'model_id': 'qwen38', 'enqueue_reason': 'daily_catch_up',
        })
        self.assertEqual(self.claim()['id'], other.pk)
        self.reader.post(self.translate, {}, format='json')
        old.refresh_from_db()
        self.assertEqual(old.scope['enqueue_reason'], 'manual')
        self.assertEqual(old.input_payload['enqueue_reason'], 'manual')
        self.assertEqual(AiJob.objects.count(), 2)
        self.assertTrue(self.complete(self.claim()).data['result_payload']['accepted_translation'])

    def test_same_eco_edit_during_translation_and_repeated_displays(self):
        enqueue(self.eco.pk)
        job = self.claim()
        self.row.change_details = self.eco.change_details = '变更图纸'
        self.row.save()
        self.eco.save()
        self.assertFalse(self.complete(job).data['result_payload']['accepted_translation'])
        self.assertEqual(enqueue(self.eco.pk), 1)
        self.assertEqual(enqueue(self.eco.pk), 0)
        data = self.reader.get(self.url + 'editor/?lang=ko').json()
        for item in [data['header'], data['details'][0]]:
            self.assertEqual(item['translations']['change_details']['text'], '')
            self.assertEqual(item['translations']['change_details']['status'], 'pending')
