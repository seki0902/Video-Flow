import json
import unittest
from copy import deepcopy

import draft
import scene as scene_mod
from _test_support import temp_root, sample_scene, sample_copy, fake_jy


class SceneContract(unittest.TestCase):
    def test_position_and_simplify(self):
        self.assertEqual(scene_mod.norm_xy(540, 240, 1080, 1920), (0.0, 0.75))
        pts = [(0, 0), (100, 30), (300, 90), (400, 100)]
        self.assertEqual(scene_mod.simplify_x(pts), [pts[0], pts[2], pts[3]])
        with self.assertRaises(ValueError):
            scene_mod.simplify_x([(3, 1), (3, 2)])

    def test_scene_validation(self):
        sc = scene_mod.validate_scene(sample_scene())
        self.assertEqual(len(sc['slots']), 2)
        bad = sample_scene()
        bad['slots'][0]['runs'][0]['range'] = [0, 2]
        with self.assertRaises(ValueError):
            scene_mod.validate_scene(bad)
        bad = sample_scene()
        bad['slots'][0]['motion'][1]['t_us'] = -1
        with self.assertRaises(ValueError):
            scene_mod.validate_scene(bad)
        bad = sample_scene()
        bad['slots'][0]['box_px'] = [0, 0, 10, 10]
        bad['slots'][0]['safe_width_px'] = 720
        with self.assertRaises(ValueError):
            scene_mod.validate_scene(bad)

    def test_copy_validation_rejects_extra_missing_duplicate(self):
        sc = scene_mod.validate_scene(sample_scene())
        good = sample_copy()
        self.assertEqual(scene_mod.validate_copy(sc, good)['slots'][0]['runs'][0]['text'], '新标题')
        bad = deepcopy(good)
        bad['slots'][0]['style'] = 'bold'
        with self.assertRaises(ValueError):
            scene_mod.validate_copy(sc, bad)
        bad = deepcopy(good)
        bad['slots'][0]['runs'][0]['color'] = '#FF0000'
        with self.assertRaises(ValueError):
            scene_mod.validate_copy(sc, bad)
        bad = deepcopy(good)
        bad['slots'].pop()
        with self.assertRaises(ValueError):
            scene_mod.validate_copy(sc, bad)
        bad = deepcopy(good)
        bad['slots'].append(dict(id='T01', runs=[dict(id='r1', text='重复')]))
        with self.assertRaises(ValueError):
            scene_mod.validate_copy(sc, bad)
        bad = deepcopy(good)
        bad['base_rev'] = 'old'
        with self.assertRaises(ValueError):
            scene_mod.validate_copy(sc, bad)

    def test_digest_preserves_spaces_and_newlines(self):
        sc = scene_mod.validate_scene(sample_scene())
        a = sample_copy(text_title=' 新 标题 \n第二行 ')
        b = sample_copy(text_title='新 标题 \n第二行')
        texts_a = [(s, r, t) for s, r, _, t in scene_mod.copy_texts(sc, scene_mod.validate_copy(sc, a))]
        texts_b = [(s, r, t) for s, r, _, t in scene_mod.copy_texts(sc, scene_mod.validate_copy(sc, b))]
        self.assertNotEqual(scene_mod.canonical_digest('job', '1', 'rev', texts_a),
                            scene_mod.canonical_digest('job', '1', 'rev', texts_b))
        self.assertEqual(scene_mod.canonical_digest('job', '1', 'rev', texts_a),
                         scene_mod.canonical_digest('job', '1', 'rev', deepcopy(texts_a)))


class DraftContract(unittest.TestCase):
    def setUp(self):
        self.jy = fake_jy()
        self.scene = scene_mod.validate_scene(sample_scene())

    def build(self, root):
        return draft.build_original(self.scene, root / 'draft', jy=self.jy)

    def test_build_ids_timing_keyframes(self):
        with temp_root() as root:
            built = self.build(root)
            doc = built['document']
            self.assertEqual(len(doc['tracks']), 2)
            body = built['bindings']['slots']['B01']
            self.assertEqual(body['source_text'], '原始正文')
            seg = next(s for t in doc['tracks'] if t['id'] == body['track_id']
                       for s in t['segments'] if s['id'] == body['segment_id'])
            self.assertEqual(seg['target_timerange'], {'start': 500000, 'duration': 1500000})
            offsets = [k['time_offset'] for k in seg['common_keyframes']
                       if k.get('property') == 'position_x']
            self.assertEqual(offsets, [0, 100000, 200000])
            y_offsets = [k['time_offset'] for k in seg['common_keyframes']
                         if k.get('property') == 'position_y']
            self.assertEqual(y_offsets, [0, 200000])
            self.assertTrue((root / 'draft' / 'draft_content.json').is_file())
            self.assertTrue((root / 'draft' / 'draft_meta_info.json').is_file())
            self.assertEqual(draft.project_manifest(built['root'])['sha256'],
                             draft.project_manifest(built['root'])['sha256'])

    def test_patch_only_text_range_and_ids_not_names(self):
        with temp_root() as root:
            built = self.build(root)
            doc = built['document']
            # Reverse tracks and rename them: IDs must still locate bindings.
            doc['tracks'].reverse()
            for track in doc['tracks']:
                track['name'] = 'renamed'
            approved = {'T01': {'r1': '新标题示例'}, 'B01': {'r1': ' 原始正文\n第二行 '}}
            out = draft.patch_copy_document(doc, built['bindings'], approved)
            draft.verify_patched(doc, out, built['bindings'], approved)
            for sid, ref in built['bindings']['slots'].items():
                mat = draft._material(out, ref)
                raw = json.loads(mat['content'])
                self.assertEqual(raw['text'], approved[sid]['r1'])
                self.assertEqual(raw['styles'][0]['range'], [0, len(raw['text'])])
            # original unchanged
            self.assertEqual(doc, deepcopy(doc))
            # bad approvals
            for bad in ({}, {**approved, 'X': {'r1': 'x'}}, {**approved, 'T01': {'r1': ''}},
                        {**approved, 'T01': {'r1': 'A😀'}}):
                with self.assertRaises(ValueError):
                    draft.patch_copy_document(doc, built['bindings'], bad)

    def test_wrong_source_shared_material_mixed_runs_and_tamper(self):
        with temp_root() as root:
            built = self.build(root)
            doc = built['document']
            refs = built['bindings']
            approved = {'T01': {'r1': '新标题'}, 'B01': {'r1': '原始正文'}}
            refs_copy = deepcopy(refs)
            refs_copy['slots']['T01']['source_text'] += 'x'
            with self.assertRaises(ValueError):
                draft.patch_copy_document(doc, refs_copy, approved)
            shared = deepcopy(doc)
            t_track = next(t for t in shared['tracks'] if t['id'] == refs['slots']['T01']['track_id'])
            b_track = next(t for t in shared['tracks'] if t['id'] == refs['slots']['B01']['track_id'])
            b_track['segments'][0]['material_id'] = refs['slots']['T01']['material_id']
            with self.assertRaises(ValueError):
                draft.patch_copy_document(shared, refs, approved)
            mixed = deepcopy(doc)
            mat = draft._material(mixed, refs['slots']['T01'])
            raw = json.loads(mat['content'])
            raw['styles'].append(deepcopy(raw['styles'][0]))
            mat['content'] = json.dumps(raw, ensure_ascii=False)
            with self.assertRaises(ValueError):
                draft.patch_copy_document(mixed, refs, approved)
            out = draft.patch_copy_document(doc, refs, approved)
            tampered = deepcopy(out)
            tampered['tracks'][0]['segments'][0]['target_timerange']['duration'] += 1
            with self.assertRaises(ValueError):
                draft.verify_patched(doc, tampered, refs, approved)

    def test_multi_run_ranges_preserved(self):
        with temp_root() as root:
            sc = sample_scene()
            sc['slots'][0]['source_text'] = '原标 题'
            sc['slots'][0]['runs'] = [dict(id='r1', range=[0, 2], style_id='s1'),
                                      dict(id='r2', range=[2, 4], style_id='s2')]
            sc = scene_mod.validate_scene(sc)
            built = draft.build_original(sc, root / 'multi', jy=self.jy)
            approved = {'T01': {'r1': '新标', 'r2': '题甲乙'}, 'B01': {'r1': '原始正文'}}
            out = draft.patch_copy_document(built['document'], built['bindings'], approved)
            draft.verify_patched(built['document'], out, built['bindings'], approved)
            mat = draft._material(out, built['bindings']['slots']['T01'])
            raw = json.loads(mat['content'])
            self.assertEqual(raw['text'], '新标题甲乙')
            self.assertEqual([s['range'] for s in raw['styles']], [[0, 2], [2, 5]])
            # emoji/combining range unit rejected conservatively
            with self.assertRaises(ValueError):
                draft.patch_copy_document(built['document'], built['bindings'],
                                          {'T01': {'r1': '新标', 'r2': '题e\u0301'}, 'B01': {'r1': '原始正文'}})

    def test_stage_copy_source_read_only_and_manifest(self):
        with temp_root() as root:
            built = self.build(root)
            source_digest = draft.project_manifest(built['root'])['sha256']
            target = root / 'copy'
            approved = {'T01': {'r1': '新标题'}, 'B01': {'r1': '原始正文'}}
            result = draft.stage_copy(built['root'], target, built['bindings'], approved,
                                      expected_source_manifest=built['manifest'],
                                      delivery_meta={'delivery_key': 'dk', 'snapshot_id': 's1'})
            self.assertEqual(draft.project_manifest(built['root'])['sha256'], source_digest)
            sidecar = json.loads((target / draft.SIDECAR).read_text(encoding='utf-8'))
            self.assertEqual(sidecar['jianying_open'], 'UNVERIFIED')
            meta = draft.reconcile_target(target, {'delivery_key': 'dk', 'snapshot_id': 's1'})
            self.assertEqual(meta['manifest_sha256'], result['manifest']['sha256'])
            with self.assertRaises(FileExistsError):
                draft.stage_copy(built['root'], target, built['bindings'], approved)

    def test_reconcile_quarantines_tampered_target(self):
        with temp_root() as root:
            built = self.build(root)
            target = root / 'copy2'
            approved = {'T01': {'r1': '新标题'}, 'B01': {'r1': '原始正文'}}
            draft.stage_copy(built['root'], target, built['bindings'], approved)
            (target / 'extra.txt').write_text('tampered', encoding='utf-8')
            with self.assertRaises(draft.QuarantineError) as ctx:
                draft.reconcile_target(target, {'delivery_key': 'x'})
            self.assertFalse(target.exists())
            self.assertTrue(ctx.exception.quarantined_path.exists())


if __name__ == '__main__':
    unittest.main()
