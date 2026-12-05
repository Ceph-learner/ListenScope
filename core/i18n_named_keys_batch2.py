"""Named tr_key entries for Issue #75 batch 2 (spectrum/chroma/resource widgets)."""
from __future__ import annotations

NAMED_TR_KEYS_BATCH2: dict[str, dict[str, str]] = {'chroma.12_bin_chroma': {'en': '12-BIN CHROMA',
                          'ja': '12-BIN CHROMA // リアルタイムクロマ分布',
                          'ko': '12-BIN CHROMA // 실시간 크로마 분포',
                          'zh': '12-BIN CHROMA // 实时色度分布'},
 'chroma.2nd_candidate': {'en': '2nd Candidate: -',
                          'ja': '第2候補: -',
                          'ko': '2순위 후보: -',
                          'zh': '第二候选: -'},
 'chroma.2nd_candidate_2': {'en': '2nd Candidate: ',
                            'ja': '第2候補: ',
                            'ko': '2순위 후보: ',
                            'zh': '第二候选: '},
 'chroma.auto_track_reset': {'en': 'Auto Track Reset',
                             'ja': '曲変更自動リセット',
                             'ko': '곡 변경 자동 리셋',
                             'zh': '自动切歌重置'},
 'chroma.autocorr_peak': {'en': ' (Autocorr Peak: ',
                          'ja': ' (自己相関ピーク: ',
                          'ko': ' (자기상관 피크: ',
                          'zh': ' (自相关峰: '},
 'chroma.bass': {'en': ' [Bass]', 'ja': ' [低音域]', 'ko': ' [저음역]', 'zh': ' [低音区]'},
 'chroma.bb_instrument_2_trumpet_clarinet': {'en': 'Bb Instrument (+2: Trumpet/Clarinet)',
                                             'ja': 'Bb管 (+2: トランペット/クラリネット)',
                                             'ko': 'Bb 악기 (+2: 트럼펫/클라리넷)',
                                             'zh': '降B乐器 (+2: 小号/单簧管)'},
 'chroma.bpm.alt_suffix': {'en': ' | alt: {v0:.1f}',
                           'ja': ' | 候補: {v0:.1f}',
                           'ko': ' | 후보: {v0:.1f}',
                           'zh': ' | 候选: {v0:.1f}'},
 'chroma.bpm.stability_line': {'en': 'Tempo Stability: {v0} (Autocorr Peak: {v1:.2f}){v2}',
                               'ja': '템ポ安定度: {v0} (自己相関ピーク: {v1:.2f}){v2}',
                               'ko': '템포 안정도: {v0} (자기상관 피크: {v1:.2f}){v2}',
                               'zh': '节拍稳定度: {v0} (自相关峰: {v1:.2f}){v2}'},
 'chroma.bpm.value': {'en': 'BPM: {v0:.1f}',
                      'ja': 'BPM: {v0:.1f}',
                      'ko': 'BPM: {v0:.1f}',
                      'zh': 'BPM: {v0:.1f}'},
 'chroma.btn.chord_practice': {'en': 'Chord Practice', 'ja': 'コード練習', 'ko': '코드 연습', 'zh': '练习和弦'},
 'chroma.btn.reset_harmony_full': {'en': 'Reset Harmony (Chord/Key/BPM)',
                                   'ja': '和声リセット (コード/調性/BPM)',
                                   'ko': '화성 리셋 (코드/조성/BPM)',
                                   'zh': '换歌重置 (和弦/调性/BPM)'},
 'chroma.btn.reset_harmony_short': {'en': 'Reset Harmony',
                                    'ja': '和声リセット',
                                    'ko': '화성 리셋',
                                    'zh': '换歌重置'},
 'chroma.capo_1_1_st_shape': {'en': 'Capo 1 (-1 st shape)',
                              'ja': 'Capo 1 (-1 半音フォーム)',
                              'ko': 'Capo 1 (-1 반음 운지)',
                              'zh': 'Capo 1 (-1 半音指型)'},
 'chroma.capo_2_2_st_shape': {'en': 'Capo 2 (-2 st shape)',
                              'ja': 'Capo 2 (-2 半音フォーム)',
                              'ko': 'Capo 2 (-2 반음 운지)',
                              'zh': 'Capo 2 (-2 半音指型)'},
 'chroma.capo_3_3_st_shape': {'en': 'Capo 3 (-3 st shape)',
                              'ja': 'Capo 3 (-3 半音フォーム)',
                              'ko': 'Capo 3 (-3 반음 운지)',
                              'zh': 'Capo 3 (-3 半音指型)'},
 'chroma.capo_4_4_st_shape': {'en': 'Capo 4 (-4 st shape)',
                              'ja': 'Capo 4 (-4 半音フォーム)',
                              'ko': 'Capo 4 (-4 반음 운지)',
                              'zh': 'Capo 4 (-4 半音指型)'},
 'chroma.capo_5_5_st_shape': {'en': 'Capo 5 (-5 st shape)',
                              'ja': 'Capo 5 (-5 半音フォーム)',
                              'ko': 'Capo 5 (-5 반음 운지)',
                              'zh': 'Capo 5 (-5 半音指型)'},
 'chroma.capo_6_6_st_shape': {'en': 'Capo 6 (-6 st shape)',
                              'ja': 'Capo 6 (-6 半音フォーム)',
                              'ko': 'Capo 6 (-6 반음 운지)',
                              'zh': 'Capo 6 (-6 半音指型)'},
 'chroma.capo_7_7_st_shape': {'en': 'Capo 7 (-7 st shape)',
                              'ja': 'Capo 7 (-7 半音フォーム)',
                              'ko': 'Capo 7 (-7 반음 운지)',
                              'zh': 'Capo 7 (-7 半音指型)'},
 'chroma.card.chord_inference': {'en': 'Chord Estimate',
                                 'ja': 'コード推定',
                                 'ko': '코드 추정',
                                 'zh': '和弦推测'},
 'chroma.card.key_inference': {'en': 'Key Estimate', 'ja': '調性推定', 'ko': '조성 추정', 'zh': '调性推测'},
 'chroma.card.rhythm_pitch_metronome': {'en': 'Tempo · Pitch · CPU Metronome',
                                        'ja': 'テンポ・ピッチ・CPUメトロノーム',
                                        'ko': '템포 · 음고 · CPU 메트로놈',
                                        'zh': '节拍 · 音高 · CPU 节拍器'},
 'chroma.chord.concert_suffix': {'en': ' (Concert {v0})',
                                 'ja': ' (実音 {v0})',
                                 'ko': ' (실음 {v0})',
                                 'zh': ' (实音 {v0})'},
 'chroma.chord.transposed_primary': {'en': '{v0} (Concert {v1})',
                                     'ja': '{v0} (実音 {v1})',
                                     'ko': '{v0} (실음 {v1})',
                                     'zh': '{v0} (实音 {v1})'},
 'chroma.chord_degree': {'en': 'Chord & Degree', 'ja': 'コード名と度数', 'ko': '코드명 + 도수', 'zh': '和弦名与级数'},
 'chroma.chroma_heatmap_30s': {'en': 'CHROMA HEATMAP (30S)',
                               'ja': 'CHROMA HEATMAP // 時系列ヒートマップ (30s)',
                               'ko': 'CHROMA HEATMAP // 시계열 히트맵 (30s)',
                               'zh': 'CHROMA HEATMAP // 有界时序热图 (30s)'},
 'chroma.concert': {'en': ' | Concert ', 'ja': ' | 実音 ', 'ko': ' | 실음 ', 'zh': ' | 实音 '},
 'chroma.concert_2': {'en': ' (Concert ', 'ja': ' (実音 ', 'ko': ' (실음 ', 'zh': ' (实音 '},
 'chroma.concert_pitch_0': {'en': 'Concert Pitch (0)',
                            'ja': '原調 / 実音 (0)',
                            'ko': '원키 / 실음 (0)',
                            'zh': '原调 / 实音 (0)'},
 'chroma.count_in_1_bar': {'en': 'Count-In (1 Bar)',
                           'ja': 'カウントイン (1小節)',
                           'ko': '예비박 (1마디)',
                           'zh': '预备拍 (1小节)'},
 'chroma.display_sync_double_time_bpm_2_without_altering_analyzer': {'en': 'Display & sync '
                                                                           'double-time BPM (×2, '
                                                                           'without altering '
                                                                           'analyzer state)',
                                                                     'ja': 'ダブルタイム BPM 表示と同期 '
                                                                           '(×2、解析器内部状態は変更なし)',
                                                                     'ko': '더블타임 BPM 표시 및 동기화 (×2, '
                                                                           '분석기 내부 상태 유지)',
                                                                     'zh': '显示与同步倍速 BPM '
                                                                           '(×2，不改分析器内部状态)'},
 'chroma.display_sync_half_time_bpm_2_without_altering_analyzer_s': {'en': 'Display & sync '
                                                                           'half-time BPM (÷2, '
                                                                           'without altering '
                                                                           'analyzer state)',
                                                                     'ja': 'ハーフタイム BPM 表示と同期 '
                                                                           '(÷2、解析器内部状態は変更なし)',
                                                                     'ko': '하프타임 BPM 표시 및 동기화 (÷2, '
                                                                           '분석기 내부 상태 유지)',
                                                                     'zh': '显示与同步半速 BPM '
                                                                           '(÷2，不改分析器内部状态)'},
 'chroma.eb_instrument_9_alto_sax': {'en': 'Eb Instrument (+9: Alto Sax)',
                                     'ja': 'Eb管 (+9: アルトサックス)',
                                     'ko': 'Eb 악기 (+9: 알토 색소폰)',
                                     'zh': '降E乐器 (+9: 中音萨克斯)'},
 'chroma.f_horn_7': {'en': 'F Horn (+7)', 'ja': 'Fホルン (+7)', 'ko': 'F 호른 (+7)', 'zh': 'F调圆号 (+7)'},
 'chroma.half_step_down_eb_1': {'en': 'Half-Step Down / Eb (+1)',
                                'ja': '半音下げ / Ebチューニング (+1)',
                                'ko': '반음 내림 / Eb 튜닝 (+1)',
                                'zh': '降半音 / Eb调弦 (+1)'},
 'chroma.help.bpm_tempo_dominant_pitch_cents_deviation_meter': {'en': 'BPM Tempo, Dominant Pitch & '
                                                                      'Cents Deviation Meter',
                                                                'ja': 'BPMテンポ・基本ピッチ＆セント偏差バー',
                                                                'ko': 'BPM 템포, 기본 음고 및 센트 편차 바',
                                                                'zh': 'BPM 节拍、主音高与音分偏差条'},
 'chroma.help.chord_body': {'en': '• Matches live 12-bin chroma vectors against 24 Major/Minor '
                                  'templates via cosine similarity.\n'
                                  '• Roman Degree automatically maps the active chord into the '
                                  'detected key (e.g., Am = vi in C major).\n'
                                  '• Higher correlation and larger margin over 2nd candidate light '
                                  'up more dots on the right stability matrix.',
                            'ja': '• 12半音クロマベクトルを24種のメジャー/マイナー和音テンプレートとコサイン類似度で照合します。\n'
                                  '• 相対度数は検出キーに対するローマ度数（例: CメジャーでのAm = vi）を自動算出します。\n'
                                  '• 相関が高く第2候補との差が大きいほど右側のドットマトリクスが多く点灯します。',
                            'ko': '• 12반음 크로마 벡터와 24개 장/단 3화음 템플릿의 코사인 유사도를 매칭합니다.\n'
                                  '• 상대 도수는 현재 주조 기준 로마 숫자 도수(예: C장조의 Am = vi)를 자동 계산합니다.\n'
                                  '• 상관도와 2순위 격차가 클수록 오른쪽 도트 매트릭스가 더 많이 점등됩니다.',
                            'zh': '• <b>识别原理</b>：基于 12 音级色度向量与 24 个大/小三和弦模板进行余弦相关匹配。<br/>• '
                                  '<b>相对级数</b>：自动计算当前和弦在主调中的罗马数字级数（如 C 大调下 Am 为 vi 级）。<br/>• '
                                  '<b>相关度与差值</b>：相关度越接近 1.0、与第二候选差值越大，代表和弦越清晰稳定（右侧点阵亮起更多格）。'},
 'chroma.help.k_s_sliding_window_key_estimation_modulation_alert': {'en': 'K-S Sliding Window Key '
                                                                          'Estimation & Modulation '
                                                                          'Alert',
                                                                    'ja': 'K-S スライディング窓 調性推定＆転調警告',
                                                                    'ko': 'K-S 슬라이딩 윈도우 조성 추정 및 전조 '
                                                                          '경고',
                                                                    'zh': 'K-S 滑动窗口调性推测与转调预警'},
 'chroma.help.key_body': {'en': '• Runs Krumhansl-Schmuckler tonal profile correlation over a '
                                '15–30s sliding chroma window.\n'
                                '• Displays Relative Major/Minor relationships (e.g., C major / A '
                                'minor) and flags possible key modulations.',
                          'ja': '• 直近15〜30秒のクロマ分布に Krumhansl-Schmuckler 法を適用して主調を推定します。\n'
                                '• 平行調（例: C major / A minor）の関係や転調の兆候を警告表示します。',
                          'ko': '• 최근 15–30초 크로마 분포에 Krumhansl-Schmuckler 인지 음계 프로파일을 적용해 조성을 '
                                '추정합니다.\n'
                                '• 나란한조 관계(예: C major / A minor)와 전조 가능성을 표시합니다.',
                          'zh': '• <b>算法</b>：采用 Krumhansl-Schmuckler 认知音级轮廓算法，在最近约 15–30 '
                                '秒滑动窗口内累积色度分布估算全局主调。<br/>• <b>关系大小调</b>：如 C major 与 A minor '
                                '共用相同自然音阶，第二候选会提示关系调或平行调。<br/>• '
                                '<b>[可能转调]</b>：当近期窗口与长窗口调性发生显著偏移时自动高亮提醒，谨防歌曲中途升调/转调。'},
 'chroma.help.metronome_body': {'en': "Click 'Tap Tempo' two or more times to lock onto any "
                                      "groove. Both 'Overlay Click' and 'Count-In (1 Bar)' are "
                                      'synthesized purely on CPU and automatically follow '
                                      '0.5x–1.25x speed changes.',
                                'ja': '「Tapテンポ」を2回以上押すと即座にBPMを算出します。再生連動クリックと1小節カウントインは純CPU合成で '
                                      '0.5x–1.25x 変速にも自動追従します。',
                                'ko': "'탭 템포'를 2회 이상 누르면 속도를 즉시 추정합니다. 재생 연동 메트로놈과 1마디 카운트인은 순수 "
                                      'CPU 합성으로 0.5x–1.25x 배속 변화에 자동 동기화됩니다.',
                                'zh': '连续点击「Tap 定速」两次以上即可估算速度；「随播节拍器」与「预备拍」均纯 CPU 混音合成，支持 '
                                      '0.5×–1.25× 变速同速跟随。'},
 'chroma.help.progression_body': {'en': '• Records the latest 12 stable chord transitions. In '
                                        "'Chord & Degree' mode, displays compact single-line "
                                        'format (e.g. C[I] → G[V] → Am[vi]).\n'
                                        '• Click CHORD_PRACTICE to match common progressions, '
                                        'audition them, or export a Cubase-ready MIDI file.',
                                  'ja': '• 直近12回の安定コード推移を記録。「コード名と度数」では C[I] → G[V] → Am[vi] '
                                        'の1行コンパクト形式で表示します。\n'
                                        '• 「コード練習」から定番進行の照合・試聴・Cubase互換MIDI出力が可能です。',
                                  'ko': "• 최근 12회의 안정적인 코드 전환을 기록하며 '코드명 + 도수' 모드에서 한 줄 컴팩트 "
                                        '형식(C[I] → G[V] → Am[vi])으로 표시합니다.\n'
                                        '• 코드 연습 버튼을 누르면 대표 진행 매칭, 미리듣기 및 Cubase 호환 MIDI 내보내기가 '
                                        '가능합니다.',
                                  'zh': '• <b>最近和弦进行</b>：记录最近 12 次稳定和弦切换轨迹。选择「和弦名与级数」时会以单行紧凑格式（如 '
                                        '<code>C[I] → G[V] → Am[vi]</code>）呈现，鼠标悬停可查看完整 12 '
                                        '步历史，绝不折行撑乱界面。<br/>• '
                                        '<b>练习和弦</b>：点击右侧按钮可将当前识别到的和弦与调性快照带入和弦练习台，自动匹配常见套路（如卡农、4536251）、支持本地合成试听并导出 '
                                        'Cubase 标准 MIDI。'},
 'chroma.help.realtime_chord_estimation_stability': {'en': 'Realtime Chord Estimation & Stability',
                                                     'ja': 'リアルタイムコード推定＆安定度',
                                                     'ko': '실시간 코드 추정 및 안정도',
                                                     'zh': '实时和弦推测与稳定度'},
 'chroma.help.recent_chord_progression_practice_workflow': {'en': 'Recent Chord Progression & '
                                                                  'Practice Workflow',
                                                            'ja': '直近コード進行＆コード練習ワークフロー',
                                                            'ko': '최근 코드 진행 및 코드 연습 워크플로',
                                                            'zh': '最近和弦进行与练习和弦工作流'},
 'chroma.help.rhythm_body': {'en': "• BPM tracks onset autocorrelation peaks; click 'Sync BPM' to "
                                   'copy into the metronome.\n'
                                   '• Pitch displays the dominant fundamental note name, Hz, and '
                                   'cents tuning offset bar.',
                             'ja': '• BPMはオンセット自己相関ピークから推定し、「検出BPM同期」でメトロノームへ即反映できます。\n'
                                   '• ピッチメーターは最有力基音の音名・Hz・セント偏差をリアルタイム表示します。',
                             'ko': "• BPM은 온셋 자기상관 피크로 속도를 추정하며 '감지 BPM 동기화'로 메트로놈에 즉시 적용할 수 "
                                   '있습니다.\n'
                                   '• 음고 미터는 현재 가장 뚜렷한 기음의 음명, Hz, 센트 편차를 실시간 표시합니다.',
                             'zh': '• <b>BPM 速度</b>：基于瞬态包络自相关峰值估算歌曲速度，点击「同步检测BPM」可一键赋给节拍器。<br/>• '
                                   '<b>主音高与 MIDI 编号</b>：实时输出当前最显著基频的音名、MIDI 编号、赫兹频率及音分偏差 '
                                   '(cents)。<br/>• <b>音分校准尺</b>：中心为 0c 标准音高（±5c 内绿色精准、±20c '
                                   '内黄色微偏、>20c 红色偏离）。'},
 'chroma.help.tap_tempo_pure_cpu_metronome': {'en': 'Tap Tempo & Pure-CPU Metronome',
                                              'ja': 'Tapテンポ＆純CPUメトロノーム',
                                              'ko': '탭 템포 및 순수 CPU 메트로놈',
                                              'zh': 'Tap 定速与纯 CPU 节拍器'},
 'chroma.insufficient_reset_waiting_for_new_audio': {'en': 'Insufficient · Reset, waiting for new '
                                                           'audio',
                                                     'ja': '不足 · リセット済、新しい音声を待機中',
                                                     'ko': '데이터 부족 · 초기화됨, 새 오디오 대기 중',
                                                     'zh': 'Insufficient · 已重置，等待新音频'},
 'chroma.insufficient_waiting_for_audio': {'en': 'Insufficient · Waiting for audio',
                                           'ja': '不足 · 音声待機中',
                                           'ko': '데이터 부족 · 오디오 대기 중',
                                           'zh': 'Insufficient · 等待音频'},
 'chroma.key.transposed_primary': {'en': '{v0} (Concert {v1})',
                                   'ja': '{v0} (実音 {v1})',
                                   'ko': '{v0} (실음 {v1})',
                                   'zh': '{v0} (实音 {v1})'},
 'chroma.label.chord_second': {'en': '2nd Candidate: {v0}',
                               'ja': '第2候補: {v0}',
                               'ko': '2순위 후보: {v0}',
                               'zh': '第二候选: {v0}'},
 'chroma.label.degree': {'en': 'Roman Degree: {v0}',
                         'ja': '相対度数: {v0}',
                         'ko': '상대 도수: {v0}',
                         'zh': '相对级数: {v0}'},
 'chroma.label.degree_dash': {'en': 'Roman Degree: -',
                              'ja': '相対度数: -',
                              'ko': '상대 도수: -',
                              'zh': '相对级数: -'},
 'chroma.label.key_second': {'en': '2nd Candidate: {v0}',
                             'ja': '第2候補: {v0}',
                             'ko': '2순위 후보: {v0}',
                             'zh': '第二候选: {v0}'},
 'chroma.label.second_dash': {'en': '2nd Candidate: -',
                              'ja': '第2候補: -',
                              'ko': '2순위 후보: -',
                              'zh': '第二候选: -'},
 'chroma.label.tones': {'en': 'Tones: {v0}',
                        'ja': '構成音: {v0}',
                        'ko': '구성음: {v0}',
                        'zh': '构成音: {v0}'},
 'chroma.label.tones_dash': {'en': 'Tones: -', 'ja': '構成音: -', 'ko': '구성음: -', 'zh': '构成音: -'},
 'chroma.metronome.volume': {'en': 'Vol: {v0}%',
                             'ja': '音量: {v0}%',
                             'ko': '볼륨: {v0}%',
                             'zh': '音量: {v0}%'},
 'chroma.mod.possible': {'en': ' [Modulation?]',
                         'ja': ' [転調の可能性]',
                         'ko': ' [전조 가능]',
                         'zh': ' [可能转调]'},
 'chroma.modulation': {'en': ' [Modulation?]',
                       'ja': ' [転調の可能性]',
                       'ko': ' [전조 가능]',
                       'zh': ' [可能转调]'},
 'chroma.n_silent': {'en': 'N (Silent)', 'ja': 'N (無音)', 'ko': 'N (무음)', 'zh': 'N (静音)'},
 'chroma.n_silent_token': {'en': 'N (Silent)', 'ja': 'N (無音)', 'ko': 'N (무음)', 'zh': 'N (静音)'},
 'chroma.note_key_center_differs_from_key_signature_relative_majo': {'en': 'Note: Key center '
                                                                           'differs from Key '
                                                                           'Signature; relative '
                                                                           'major/minor and modal '
                                                                           'interchange share '
                                                                           'signatures.',
                                                                     'ja': '注: 調性中心(Key)と調号(Key '
                                                                           'Signature)は必ずしも一致せず、平行調やモード借用で同じ調号を共有します。',
                                                                     'ko': '참고: 조성 중심(Key)과 조표(Key '
                                                                           'Signature)는 동일하지 않으며, '
                                                                           '나란한조/모드 혼용은 조표를 공유할 수 '
                                                                           '있습니다.',
                                                                     'zh': '说明: 调性中心(Key)与调号(Key '
                                                                           'Signature)并不完全等同，关系大小调/调式混合可能共用调号。'},
 'chroma.overlay_click': {'en': 'Overlay Click',
                          'ja': '再生連動メトロノーム',
                          'ko': '재생 시 메트로놈',
                          'zh': '随播节拍器'},
 'chroma.pitch': {'en': 'Pitch: -', 'ja': '基本ピッチ: -', 'ko': '기본 음고: -', 'zh': '主音高: -'},
 'chroma.pitch.bass_tag': {'en': ' [Bass]', 'ja': ' [低音域]', 'ko': ' [저음역]', 'zh': ' [低音区]'},
 'chroma.pitch.elided_prefix': {'en': 'Pitch: -',
                                'ja': '基本ピッチ: -',
                                'ko': '기본 음고: -',
                                'zh': '主音高: -'},
 'chroma.pitch.fallback': {'en': 'Pitch: {v0}',
                           'ja': '基本ピッチ: {v0}',
                           'ko': '기본 음고: {v0}',
                           'zh': '主音高: {v0}'},
 'chroma.pitch.label_prefix': {'en': 'Pitch:', 'ja': '基本ピッチ:', 'ko': '기본 음고:', 'zh': '主音高:'},
 'chroma.pitch.polyphonic_line': {'en': 'Pitch: Polyphonic audio, no single fundamental',
                                  'ja': '基本ピッチ: ポリフォニック音声（単一主音なし）',
                                  'ko': '기본 음고: 다성부 오디오, 단일 주음 없음',
                                  'zh': '主音高: 多声部音频，无单一主音'},
 'chroma.pitch.single': {'en': 'Pitch: {v0} (MIDI {v1} · {v2:.1f} Hz, {v3:+.1f} cents)',
                         'ja': '基本ピッチ: {v0} (MIDI {v1} · {v2:.1f} Hz, {v3:+.1f} cents)',
                         'ko': '기본 음고: {v0} (MIDI {v1} · {v2:.1f} Hz, {v3:+.1f} cents)',
                         'zh': '主音高: {v0} (MIDI {v1} · {v2:.1f} Hz, {v3:+.1f} cents)'},
 'chroma.pitch.transpose': {'en': 'Pitch: {v0} (MIDI {v1} | Concert {v2} MIDI {v3} · {v4:.1f} Hz, '
                                  '{v5:+.1f} cents){v6}',
                            'ja': '基本ピッチ: {v0} (MIDI {v1} | 実音 {v2} MIDI {v3} · {v4:.1f} Hz, '
                                  '{v5:+.1f} cents){v6}',
                            'ko': '기본 음고: {v0} (MIDI {v1} | 실음 {v2} MIDI {v3} · {v4:.1f} Hz, '
                                  '{v5:+.1f} cents){v6}',
                            'zh': '主音高: {v0} (MIDI {v1} | 实音 {v2} MIDI {v3} · {v4:.1f} Hz, '
                                  '{v5:+.1f} cents){v6}'},
 'chroma.pitch_2': {'en': 'Pitch: ', 'ja': '基本ピッチ: ', 'ko': '기본 음고: ', 'zh': '主音高: '},
 'chroma.pitch_polyphonic_audio_no_single_fundamental': {'en': 'Pitch: Polyphonic audio, no single '
                                                               'fundamental',
                                                         'ja': '基本ピッチ: ポリフォニック音声（単一主音なし）',
                                                         'ko': '기본 음고: 다성부 오디오, 단일 주음 없음',
                                                         'zh': '主音高: 多声部音频，无单一主音'},
 'chroma.progression.line': {'en': 'Recent Progression (<=12 steps): {v0}',
                             'ja': '直近コード進行 (最大12ステップ): {v0}',
                             'ko': '최근 코드 진행 (최대 12스텝): {v0}',
                             'zh': '最近和弦进行 (最多 12 步): {v0}'},
 'chroma.progression.tooltip': {'en': 'Full recent chord progression ({v0}/12 steps):\n{v1}',
                                'ja': '直近のコード進行（{v0}/12）:\n{v1}',
                                'ko': '전체 최근 코드 진행 ({v0}/12스텝):\n{v1}',
                                'zh': '完整最近和弦进行 ({v0}/12 步):\n{v1}'},
 'chroma.progression_mode.both': {'en': 'Chord & Degree',
                                  'ja': 'コード名と度数',
                                  'ko': '코드명 + 도수',
                                  'zh': '和弦名与级数'},
 'chroma.progression_mode.chords': {'en': 'Chords', 'ja': 'コード名', 'ko': '코드명', 'zh': '和弦名'},
 'chroma.progression_mode.degrees': {'en': 'Degrees', 'ja': 'ローマ数字', 'ko': '로마 도수', 'zh': '罗马数字'},
 'chroma.recent_progression_12_steps': {'en': 'Recent Progression (<=12 steps): -',
                                        'ja': '直近コード進行 (最大12ステップ): -',
                                        'ko': '최근 코드 진행 (최대 12스텝): -',
                                        'zh': '最近和弦进行 (最多 12 步): -'},
 'chroma.recent_progression_12_steps_2': {'en': 'Recent Progression (<=12 steps): ',
                                          'ja': '直近コード進行 (最大12ステップ): ',
                                          'ko': '최근 코드 진행 (최대 12스텝): ',
                                          'zh': '最近和弦进行 (最多 12 步): '},
 'chroma.recent_progression_display_mode': {'en': 'Recent progression display mode',
                                            'ja': '直近コード進行の表示形式',
                                            'ko': '최근 코드 진행 표시 방식',
                                            'zh': '最近和弦进行显示方式'},
 'chroma.reset_harmony_chord_key_bpm': {'en': 'Reset Harmony (Chord/Key/BPM)',
                                        'ja': '和声リセット (コード/調性/BPM)',
                                        'ko': '화성 리셋 (코드/조성/BPM)',
                                        'zh': '换歌重置 (和弦/调性/BPM)'},
 'chroma.roman_degree': {'en': 'Roman Degree: -',
                         'ja': '相対度数: -',
                         'ko': '상대 도수: -',
                         'zh': '相对级数: -'},
 'chroma.roman_degree_2': {'en': 'Roman Degree: ', 'ja': '相対度数: ', 'ko': '상대 도수: ', 'zh': '相对级数: '},
 'chroma.sep.mid': {'en': ' · ', 'ja': ' · ', 'ko': ' · ', 'zh': ' · '},
 'chroma.smtc_auto_reset_clears_chord_key_and_bpm_history_only_af': {'en': 'SMTC Auto-Reset: '
                                                                           'clears chord, key, and '
                                                                           'BPM history only after '
                                                                           'Windows SMTC confirms '
                                                                           'a new track twice; '
                                                                           'pause/seek will not '
                                                                           'reset.',
                                                                     'ja': 'SMTC 自動曲切替リセット: '
                                                                           'Windows SMTC '
                                                                           'が新曲への切替を2回連続確認した場合のみ履歴をクリアします。',
                                                                     'ko': 'SMTC 자동 곡 전환 리셋: '
                                                                           'Windows 미디어 세션(SMTC)이 '
                                                                           '새 곡 전환을 연속 2회 확인할 때만 '
                                                                           '기록을 초기화합니다.',
                                                                     'zh': 'SMTC 自动切歌重置：仅当 Windows '
                                                                           '媒体会话 (SMTC) '
                                                                           '连续两次确认目标播放器切换了新曲目时，才自动清空和弦轨迹、调性窗口与 '
                                                                           'BPM，暂停/拖动进度条不会误重置。'},
 'chroma.smtc_monitor_standby': {'en': 'SMTC Monitor: Standby',
                                 'ja': 'SMTC監視: 待機中',
                                 'ko': 'SMTC 모니터: 대기 중',
                                 'zh': 'SMTC 曲目监测: 待启动'},
 'chroma.smtc_track_monitor_waiting_for_process_capture_or_click_': {'en': 'SMTC Track Monitor: '
                                                                           'Waiting for Process '
                                                                           'Capture (or click '
                                                                           'Reset Track manually)',
                                                                     'ja': '曲目セッション監視 (SMTC): '
                                                                           'プロセスキャプチャ待機中（手動で「曲変更リセット」も可能）',
                                                                     'ko': '트랙 세션 모니터 (SMTC): 프로세스 '
                                                                           "캡처 대기 중 (수동으로 '트랙 리셋' "
                                                                           '클릭 가능)',
                                                                     'zh': '曲目会话监测 (SMTC): '
                                                                           '待启动按进程捕获（也可随时手动点击「换歌重置」）'},
 'chroma.standalone_click': {'en': 'Standalone Click',
                             'ja': '単独メトロノーム',
                             'ko': '독립 메트로놈',
                             'zh': '独立节拍器'},
 'chroma.stop_metronome': {'en': 'Stop Metronome',
                           'ja': '単独メトロノーム停止',
                           'ko': '독립 메트로놈 중지',
                           'zh': '停止独立节拍器'},
 'chroma.sync_bpm': {'en': 'Sync BPM', 'ja': '検出BPM同期', 'ko': '감지 BPM 동기화', 'zh': '同步检测BPM'},
 'chroma.tap.adopted': {'en': 'Synced {v0:.1f} BPM',
                        'ja': '{v0:.1f} BPM を同期',
                        'ko': '동기화됨 {v0:.1f} BPM',
                        'zh': '已同步 {v0:.1f} BPM'},
 'chroma.tap.continue': {'en': 'Tap x{v0} (keep tapping...)',
                         'ja': 'Tap x{v0}（続けてタップ...）',
                         'ko': 'Tap x{v0} (계속 탭...)',
                         'zh': 'Tap x{v0} (继续点击...)'},
 'chroma.tap_tempo': {'en': 'Tap Tempo', 'ja': 'Tap テンポ', 'ko': 'Tap 템포', 'zh': 'Tap 定速'},
 'chroma.tempo_pitch_cpu_metronome': {'en': 'Tempo · Pitch · CPU Metronome',
                                      'ja': 'テンポ・ピッチ・CPUメトロノーム',
                                      'ko': '템포 · 음고 · CPU 메트로놈',
                                      'zh': '节拍 · 音高 · CPU 节拍器'},
 'chroma.tempo_stability': {'en': 'Tempo Stability: ',
                            'ja': '템ポ安定度: ',
                            'ko': '템포 안정도: ',
                            'zh': '节拍稳定度: '},
 'chroma.tempo_stability_unknown': {'en': 'Tempo Stability: Unknown',
                                    'ja': '템ポ安定度: Unknown',
                                    'ko': '템포 안정도: Unknown',
                                    'zh': '节拍稳定度: Unknown'},
 'chroma.tones': {'en': 'Tones: -', 'ja': '構成音: -', 'ko': '구성음: -', 'zh': '构成音: -'},
 'chroma.tones_2': {'en': 'Tones: ', 'ja': '構成音: ', 'ko': '구성음: ', 'zh': '构成音: '},
 'chroma.tooltip.corr': {'en': 'Correlation {v0:.2f} · Margin {v1:.2f} ({v2})',
                         'ja': '相関 {v0:.2f} · 差 {v1:.2f} ({v2})',
                         'ko': '상관도 {v0:.2f} · 차이 {v1:.2f} ({v2})',
                         'zh': '相关度 {v0:.2f} · 差值 {v1:.2f} ({v2})'},
 'chroma.track.waiting_capture': {'en': 'SMTC Monitor: Standby',
                                  'ja': 'SMTC監視: 待機中',
                                  'ko': 'SMTC 모니터: 대기 중',
                                  'zh': 'SMTC 曲目监测: 待启动'},
 'chroma.transpose.custom': {'en': 'Custom transpose ({v0:+d} semitones)',
                             'ja': 'カスタム移調 ({v0:+d} 半音)',
                             'ko': '사용자 지정 이조 ({v0:+d} 반음)',
                             'zh': '自定义移调 ({v0:+d} 半音)'},
 'chroma.transpose_capo': {'en': 'Transpose/Capo:',
                           'ja': '移調/Capo:',
                           'ko': '조옮김/Capo:',
                           'zh': '移调/Capo:'},
 'chroma.transpose_capo_changes_chord_key_display_shapes_while_ke': {'en': 'Transpose/Capo changes '
                                                                           'chord/key display '
                                                                           'shapes while keeping '
                                                                           'pitch/MIDI detection '
                                                                           'anchored to concert '
                                                                           'pitch; [Modulation?] '
                                                                           'warns on key changes.',
                                                                     'ja': '移調/カポは表示上のコード/調性のみを変え、音高と '
                                                                           'MIDI 検出は実音基準を維持します。',
                                                                     'ko': '이조/카포는 표시 운지만 변경하며 실제 '
                                                                           '음고 및 MIDI 감지는 실음을 기준으로 '
                                                                           '유지합니다.',
                                                                     'zh': '移调 / Capo '
                                                                           '与转调保护：Capo/移调仅改变和弦、调性与记谱提示的指型展示，底层检测始终锚定实音与实际 '
                                                                           'MIDI '
                                                                           '音高，避免转调后错位；遇到转调歌曲时「调性推测」卡片会亮出 '
                                                                           '[可能转调] 警告。'},
 'chroma.vol_70': {'en': 'Vol: 70%', 'ja': '音量: 70%', 'ko': '볼륨: 70%', 'zh': '音量: 70%'},
 'resource.active_ai_model_job': {'en': 'Active AI Model / Job:',
                                  'ja': '実行中 AI モデル / タスク:',
                                  'ko': '현재 AI 모델 / 작업:',
                                  'zh': '当前 AI 模型 / 任务:'},
 'resource.ai_pending_chunk_buffer': {'en': 'AI Pending / Chunk Buffer:',
                                      'ja': 'AI 待機 / チャンクバッファ:',
                                      'ko': 'AI 대기 / 청크 버퍼:',
                                      'zh': 'AI 待处理 / 分块缓冲:'},
 'resource.audio_capture_queue': {'en': 'Audio Capture Queue:',
                                  'ja': '音声キャプチャキュー:',
                                  'ko': '오디오 캡처 큐:',
                                  'zh': '音频捕获队列:'},
 'resource.bounded_diagnostic_log_last_500_entries': {'en': 'BOUNDED DIAGNOSTIC LOG // LAST 500 '
                                                            'ENTRIES',
                                                      'ja': 'BOUNDED DIAGNOSTIC LOG // 有界診断ログ '
                                                            '(直近500件)',
                                                      'ko': 'BOUNDED DIAGNOSTIC LOG // 유계 실행 로그 '
                                                            '(최근 500건)',
                                                      'zh': 'BOUNDED DIAGNOSTIC LOG // 有界运行日志 '
                                                            '(仅保留最近 500 条)'},
 'resource.core_process_ram': {'en': 'Core Process RAM:',
                               'ja': 'メインプロセス RAM:',
                               'ko': '메인 프로세스 RAM:',
                               'zh': '主进程 RAM:'},
 'resource.export.title': {'en': 'Export ListenScope Diagnostics (.zip)',
                           'ja': 'ListenScope 診断パッケージ書出 (.zip)',
                           'ko': 'ListenScope 진단 패키지 내보내기 (.zip)',
                           'zh': '导出 ListenScope 诊断排障压缩包 (.zip)'},
 'resource.export_diagnostic_bundle_zip': {'en': 'Export Diagnostic Bundle (.zip)',
                                           'ja': '診断パッケージ出力 (.zip)',
                                           'ko': '진단 패키지 내보내기 (.zip)',
                                           'zh': '导出诊断包 (.zip)'},
 'resource.export_listenscope_diagnostics_zip': {'en': 'Export ListenScope Diagnostics (.zip)',
                                                 'ja': 'ListenScope 診断パッケージ書出 (.zip)',
                                                 'ko': 'ListenScope 진단 패키지 내보내기 (.zip)',
                                                 'zh': '导出 ListenScope 诊断排障压缩包 (.zip)'},
 'resource.gpu_free_total_vram': {'en': 'GPU Free / Total VRAM:',
                                  'ja': 'GPU 空き / 総 VRAM:',
                                  'ko': 'GPU 여유 / 총 VRAM:',
                                  'zh': 'GPU 空闲 / 总 VRAM:'},
 'resource.gpu_utilization': {'en': 'GPU Utilization:',
                              'ja': 'GPU 使用率:',
                              'ko': 'GPU 사용률:',
                              'zh': 'GPU 利用率:'},
 'resource.guardrail_status': {'en': 'Guardrail Status:',
                               'ja': '資源保護ステータス:',
                               'ko': '리소스 보호 상태:',
                               'zh': '资源保护状态:'},
 'resource.hardware_telemetry_performance_ledger_diagnostics': {'en': 'Hardware Telemetry · '
                                                                      'Performance Ledger · '
                                                                      'Diagnostics',
                                                                'ja': 'ハードウェア監視・性能ログ・診断パッケージ',
                                                                'ko': '하드웨어 텔레메트리 · 성능 로그 · 진단 패키지',
                                                                'zh': '硬件资源遥测 · 性能日志 · 诊断包'},
 'resource.help.16gb_ram_8gb_vram_resource_watchdog': {'en': '16GB RAM / 8GB VRAM Resource '
                                                             'Watchdog',
                                                       'ja': '16GB RAM / 8GB VRAM リソース監視ウォッチドッグ',
                                                       'ko': '16GB RAM / 8GB VRAM 리소스 워치독 안내',
                                                       'zh': '16GB RAM / 8GB VRAM 资源看门狗说明'},
 'resource.help.telemetry_body': {'en': '• 3-Process Isolation: Core UI stays lightweight; AI stem '
                                        'separation and Basic Pitch MIDI run in dedicated worker '
                                        'subprocesses and release 100% RAM/VRAM upon exit.\n'
                                        '• Watchdog enforces thresholds and auto-triggers E-STOP '
                                        'if system memory drops critically low.',
                                  'ja': '• 3プロセス完全分離: '
                                        'メインUIは軽量に保ち、AI分離とMIDI転写は独立ワーカーで実行・終了時にメモリを100%解放します。\n'
                                        '• メモリ危険水準では自動で緊急停止します。',
                                  'ko': '• 3프로세스 격리: 메인 UI는 초경량을 유지하며 AI 분리와 MIDI 변환은 별도 워커 프로세스에서 '
                                        '실행 후 종료 시 메모리를 100% 반환합니다.\n'
                                        '• 시스템 메모리가 위험 수준에 도달하면 자동으로 긴급 정지합니다.',
                                  'zh': '• <b>三进程内存隔离</b>：主界面 Core 仅占极低内存；AI 分轨与 Basic Pitch MIDI '
                                        '均在独立子进程运行，任务结束立即释放全部 PyTorch / TensorFlow 显存与内存。<br/>• '
                                        '<b>三级内存护栏</b>：系统可用 RAM 低于提示阈值时黄灯告警，低于暂停阈值时拒绝新启动 '
                                        'AI，低于急停阈值时自动终止子进程保护 Windows 桌面与宿主不卡死。<br/>• <b>RTF '
                                        '(Real-Time Factor)</b>：AI 处理耗时与音频时长之比（RTF &lt; 1.0 '
                                        '代表处理速度比实时播放更快）。'},
 'resource.input_s': {'en': 'Input (s)', 'ja': '入力 (s)', 'ko': '입력 (s)', 'zh': '输入(s)'},
 'resource.logs_and_performance_ledgers_are_strictly_bounded_export': {'en': 'Logs and performance '
                                                                             'ledgers are strictly '
                                                                             'bounded. Export a '
                                                                             'sanitized '
                                                                             'diagnostics bundle '
                                                                             'if CUDA/WASAPI '
                                                                             'issues occur on '
                                                                             'Windows:',
                                                                       'ja': 'ログと性能要約は上限管理されています。WindowsでCUDA/WASAPI不具合時は匿名化診断パッケージを出力できます:',
                                                                       'ko': '로그와 성능 기록은 엄격히 크기가 '
                                                                             '제한됩니다. Windows에서 '
                                                                             'CUDA/WASAPI 문제 발생 시 '
                                                                             '비식별 진단 패키지를 내보낼 수 '
                                                                             '있습니다:',
                                                                       'zh': '日志与性能摘要严格有界；如在 '
                                                                             'Windows 遇到 '
                                                                             'CUDA/WASAPI '
                                                                             '故障可一键导出脱敏诊断包：'},
 'resource.low_ram.tip': {'en': '{v0:.0f} MB free: live analysis and A/B practice still run. Close '
                                'other programs before starting AI separation, or raise '
                                'pause_ram_before_ai_mb in Settings.',
                          'ja': '空きメモリ {v0:.0f} MB。ライブ解析と A/B 練習はそのまま使えます。新しい AI '
                                '分離の前に他のアプリを閉じるか、設定の pause_ram_before_ai_mb を調整してください。',
                          'ko': '현재 가용 메모리 {v0:.0f} MB: 실시간 분석 및 A/B 연습은 정상입니다. 새 AI 스템 분리 전 메모리를 '
                                '사용하는 프로그램을 종료하거나 설정에서 pause_ram_before_ai_mb를 조정하세요.',
                          'zh': '当前可用内存 {v0:.0f} MB：实时分析与 A/B 练习正常，启动新 AI 分轨前建议关闭占用内存的程序，或在设置中调整 '
                                'pause_ram_before_ai_mb。'},
 'resource.memory_vram_grid_realtime_resource_telemetry_8gb_vram_gu': {'en': 'MEMORY + VRAM GRID '
                                                                             '// REALTIME RESOURCE '
                                                                             'TELEMETRY (8GB VRAM '
                                                                             'GUARDRAIL)',
                                                                       'ja': 'MEMORY + VRAM GRID '
                                                                             '// リアルタイム資源監視 (主RAM '
                                                                             '/ AI RAM / 8GB VRAM)',
                                                                       'ko': 'MEMORY + VRAM GRID '
                                                                             '// 실시간 리소스 모니터 (주 '
                                                                             'RAM / AI RAM / 8GB '
                                                                             'VRAM)',
                                                                       'zh': 'MEMORY + VRAM GRID '
                                                                             '// 实时资源监控 (主 RAM / '
                                                                             'AI RAM / RTX 5060 Ti '
                                                                             '8GB VRAM)'},
 'resource.n_a_no_gpu_detected': {'en': 'N/A (No GPU detected)',
                                  'ja': 'N/A (GPU 未検出)',
                                  'ko': 'N/A (GPU 감지 안 됨)',
                                  'zh': 'N/A (未检测到 GPU)'},
 'resource.open_logs_folder': {'en': 'Open Logs Folder',
                               'ja': 'ログフォルダを開く',
                               'ko': '로그 폴더 열기',
                               'zh': '打开日志目录'},
 'resource.peak_ram_mb': {'en': 'Peak RAM (MB)',
                          'ja': '最大RAM (MB)',
                          'ko': '피크 RAM (MB)',
                          'zh': '峰值RAM(MB)'},
 'resource.peak_vram_mb': {'en': 'Peak VRAM (MB)',
                           'ja': '最大VRAM (MB)',
                           'ko': '피크 VRAM (MB)',
                           'zh': '峰值VRAM(MB)'},
 'resource.performance_ledger_local_ai_benchmark_logs_logs_performa': {'en': 'PERFORMANCE LEDGER '
                                                                             '// LOCAL AI '
                                                                             'BENCHMARK LOGS '
                                                                             '(logs/performance/)',
                                                                       'ja': 'PERFORMANCE LEDGER '
                                                                             '// ローカルAI性能ログ '
                                                                             '(logs/performance/)',
                                                                       'ko': 'PERFORMANCE LEDGER '
                                                                             '// 로컬 AI 성능 기록 '
                                                                             '(logs/performance/)',
                                                                       'zh': 'PERFORMANCE LEDGER '
                                                                             '// 本地 AI 性能记录 '
                                                                             '(logs/performance/)'},
 'resource.ram_name': {'en': 'RAM', 'ja': 'RAM', 'ko': 'RAM', 'zh': '内存'},
 'resource.ram_vram_healthy': {'en': 'RAM & VRAM healthy',
                               'ja': 'RAM・VRAM ともに正常',
                               'ko': 'RAM/VRAM 지표 양호',
                               'zh': '各项内存与显存指标安全'},
 'resource.seg_s': {'en': 'Seg (s)', 'ja': '分割 (s)', 'ko': '세그먼트 (s)', 'zh': '分段(s)'},
 'resource.status.low': {'en': 'Low RAM', 'ja': 'RAM不足', 'ko': '메모리 부족', 'zh': '内存偏低'},
 'resource.status.low_compact': {'en': 'Low RAM', 'ja': 'RAM不足', 'ko': '메모리 부족', 'zh': '低内存'},
 'resource.status.reasons': {'en': 'Status note: {v0}',
                             'ja': '状態: {v0}',
                             'ko': '상태 설명: {v0}',
                             'zh': '状态说明: {v0}'},
 'resource.status.safe_default': {'en': 'RAM & VRAM healthy',
                                  'ja': 'RAM・VRAM ともに正常',
                                  'ko': 'RAM/VRAM 지표 양호',
                                  'zh': '各项内存与显存指标安全'},
 'resource.status_normal': {'en': 'Status: Normal',
                            'ja': '状態: 正常',
                            'ko': '상태 설명: 정상',
                            'zh': '状态说明: 正常'},
 'resource.status_note': {'en': 'Status Note: ', 'ja': '状態説明: ', 'ko': '상태 설명: ', 'zh': '状态说明: '},
 'resource.system_free_total_ram': {'en': 'System Free / Total RAM:',
                                    'ja': 'システム空き / 総 RAM:',
                                    'ko': '시스템 가용 / 총 RAM:',
                                    'zh': '系统可用 / 总 RAM:'},
 'resource.table.device': {'en': 'Device', 'ja': 'デバイス', 'ko': '장치', 'zh': '设备'},
 'resource.table.model': {'en': 'Model', 'ja': 'モデル', 'ko': '모델', 'zh': '模型'},
 'resource.table.status': {'en': 'Status', 'ja': '状態', 'ko': '상태', 'zh': '状态'},
 'resource.time_utc': {'en': 'Time (UTC)', 'ja': '時刻 (UTC)', 'ko': '시간 (UTC)', 'zh': '时间(UTC)'},
 'resource.vram.na': {'en': 'N/A (No GPU detected)',
                      'ja': 'N/A (GPU 未検出)',
                      'ko': 'N/A (GPU 감지 안 됨)',
                      'zh': 'N/A (未检测到 GPU)'},
 'resource.vram_name': {'en': 'VRAM', 'ja': 'VRAM', 'ko': 'VRAM', 'zh': '显存'},
 'spectrum.appears_after_capture_starts': {'en': 'Appears after capture starts',
                                           'ja': 'キャプチャ開始後に表示',
                                           'ko': '캡처 시작 후 표시',
                                           'zh': '开始捕获后显示'},
 'spectrum.avg_level_rms': {'en': 'AVG LEVEL · RMS',
                            'ja': '平均レベル · RMS',
                            'ko': '평균 레벨 · RMS',
                            'zh': '平均电平 · RMS'},
 'spectrum.axis.freq_hz': {'en': 'Frequency (Hz)',
                           'ja': '周波数 (Hz)',
                           'ko': '주파수 (Hz)',
                           'zh': '频率 (Hz)'},
 'spectrum.axis.time_s': {'en': 'Time (s)', 'ja': '時間 (s)', 'ko': '시간 (s)', 'zh': '时间 (s)'},
 'spectrum.axis.time_sec': {'en': 'Time (s)', 'ja': '時間 (秒)', 'ko': '시간 (초)', 'zh': '时间 (秒)'},
 'spectrum.bands_spectrogram': {'en': 'Bands && Spectrogram',
                                'ja': '帯域エネルギーとスペクトログラム',
                                'ko': '대역 에너지 및 스펙트로그램',
                                'zh': '频带能量与声谱图'},
 'spectrum.buffered_audio_duration_in_the_fixed_120s_ring_buffer_43': {'en': 'Buffered audio '
                                                                             'duration in the '
                                                                             'fixed 120s ring '
                                                                             'buffer (~43.95 MiB '
                                                                             'PCM cap).',
                                                                       'ja': '固定 120 '
                                                                             '秒リングバッファに蓄積された有効音声長（上限約 '
                                                                             '43.95 MiB）。',
                                                                       'ko': '고정 120초 링 버퍼에 기록된 유효 '
                                                                             '오디오 길이(최대 약 43.95 '
                                                                             'MiB).',
                                                                       'zh': '固定 120 '
                                                                             '秒内存环形缓冲区已写入的有效音频时长（上限约 '
                                                                             '43.95 MiB 原始 '
                                                                             'PCM，绝不无限增长）。'},
 'spectrum.chart.fft_spectrum': {'en': 'FFT Spectrum',
                                 'ja': 'FFT スペクトル',
                                 'ko': 'FFT 스펙트럼',
                                 'zh': 'FFT 频谱'},
 'spectrum.chart.live_waveform': {'en': 'Live Waveform',
                                  'ja': 'リアルタイム波形',
                                  'ko': '실시간 파형',
                                  'zh': '实时波形'},
 'spectrum.chart.log_band_energy': {'en': 'Band Energy',
                                    'ja': '帯域エネルギー',
                                    'ko': '대역 에너지',
                                    'zh': '频带能量'},
 'spectrum.chart.recent_spectrogram': {'en': 'Recent Spectrogram',
                                       'ja': '直近スペクトログラム',
                                       'ko': '최근 스펙트로그램',
                                       'zh': '最近时频图'},
 'spectrum.fft_spectrum': {'en': 'FFT Spectrum',
                           'ja': 'FFT スペクトル',
                           'ko': 'FFT 스펙트럼',
                           'zh': 'FFT 频谱'},
 'spectrum.fft_spectrum_slope_tilt_db_oct': {'en': 'FFT Spectrum Slope Tilt (dB/oct)',
                                             'ja': 'FFT スペクトル傾斜補正 (dB/oct)',
                                             'ko': 'FFT 스펙트럼 기울기 보정 (dB/oct)',
                                             'zh': 'FFT 频谱倾斜补偿 (dB/oct)'},
 'spectrum.fixed_1': {'en': 'Fixed ±1', 'ja': '固定 ±1', 'ko': '고정 ±1', 'zh': '固定 ±1'},
 'spectrum.frequency_hz': {'en': 'Frequency (Hz)',
                           'ja': '周波数 (Hz)',
                           'ko': '주파수 (Hz)',
                           'zh': '频率 (Hz)'},
 'spectrum.help.layout_body': {'en': '• Switch between Live Monitor, Frequency Diagnosis, and '
                                     'Time-Frequency Tracking while preserving curves and zoom '
                                     'ranges.\n'
                                     '• CH-01 Waveform shows dynamics; CH-02 FFT shows harmonics; '
                                     'CH-03 Band Energy shows Sub/Bass/Mid/High balance; CH-04 '
                                     'Spectrogram tracks pitch & timbre over 30s.',
                               'ja': '• 「リアルタイムモニター / 周波数診断 / 時周波数追跡」を波形とズームを維持したまま切替可能です。\n'
                                     '• 波形・FFTスペクトル・帯域エネルギー・30秒スペクトログラムで音色と音程を可視化します。',
                               'ko': '• 실시간 모니터 / 주파수 진단 / 시주파수 추적 레이아웃을 곡선과 줌 상태를 유지한 채 전환할 수 '
                                     '있습니다.\n'
                                     '• 파형(다이내믹), FFT 스펙트럼(배음), 대역 에너지(저/중/고음), 스펙트로그램(30초 '
                                     '시간-주파수)을 제공합니다.',
                               'zh': '• <b>布局切换</b>：可随时在「实时监听 / 频率诊断 / '
                                     '时频追踪」三种画布排布间切换；切换时保留全部波形曲线与已缩放的坐标范围。<br/>• <b>CH-01 '
                                     '实时波形</b>：展示最新音频块的最大/最小包络振幅，用于观察动态与过载。<br/>• <b>CH-02 FFT '
                                     '频谱</b>：高分辨率对数频率轴频谱，便于定位基频与高次谐波峰值。<br/>• <b>CH-03 '
                                     '频带能量</b>：按人耳听感划分的对数频带能量分布（低频贝斯底鼓在左侧，高频齿音擦片在右侧）。<br/>• '
                                     '<b>CH-04 最近时频图</b>：滚动声谱瀑布图，直观追踪随时间变化的旋律线与共振峰轨迹。'},
 'spectrum.help.live_analysis_layouts_4_acoustic_plots': {'en': 'Live Analysis Layouts & 4 '
                                                                'Acoustic Plots',
                                                          'ja': 'リアルタイム解析レイアウト＆4大チャート',
                                                          'ko': '실시간 분석 레이아웃 및 4대 차트 안내',
                                                          'zh': '实时分析布局与四大图表说明'},
 'spectrum.help.peak_body': {'en': 'Instantaneous maximum sample amplitude in the current analysis '
                                   'frame; approaching 0.0 dBFS indicates clipping risk.',
                             'ja': '現在フレームの瞬間最大振幅です。0.0 dBFS に近づくとデジタルクリッピング（音割れ）の恐れがあります。',
                             'ko': '현재 분석 프레임의 순간 최대 샘플 진폭입니다. 0.0 dBFS에 가까우면 디지털 클리핑 위험이 있습니다.',
                             'zh': '当前分析帧的瞬时最大采样振幅；若接近 0.0 dBFS 说明信号逼近数字削波。'},
 'spectrum.help.pitch_body': {'en': 'Tracks the most prominent fundamental pitch in realtime using '
                                    'YIN / autocorrelation (note name, Hz, and cents offset).',
                              'ja': 'YIN / 自己相関アルゴリズムで現在最も顕著な基本音高（音名・Hz・セント偏差）をリアルタイム追跡します。',
                              'ko': 'YIN / 자기상관 기음 추적 알고리즘으로 현재 가장 뚜렷한 음고(음명, Hz, 센트 편차)를 실시간 '
                                    '표시합니다.',
                              'zh': '采用 YIN / 自相关基频算法实时追踪当前最显著音高（显示音名、Hz 频率与音分偏差 cents）。'},
 'spectrum.help.ring_body': {'en': 'Valid audio duration stored in the fixed 120-second RAM ring '
                                   'buffer (~43.95 MiB raw PCM cap; never grows unbounded).',
                             'ja': '固定120秒RAMリングバッファに蓄積された有効音声長です（生PCM上限約43.95 MiB、無制限に増加しません）。',
                             'ko': '고정 120초 RAM 순환 버퍼에 기록된 유효 오디오 길이입니다(원본 PCM 약 43.95 MiB 상한으로 무한 '
                                   '증가하지 않음).',
                             'zh': '固定 120 秒内存环形缓冲区已写入的有效音频时长（上限约 43.95 MiB 原始 PCM，绝不无限增长）。'},
 'spectrum.help.rms_body': {'en': 'RMS (Root Mean Square) reflects perceived average loudness in '
                                  'dBFS (0 dBFS = digital full scale).',
                            'ja': 'RMS（実効値）は人間の聴感に近い平均音量を dBFS 単位で示します（0 dBFS = フルスケール）。',
                            'ko': 'RMS(제곱평균제곱근)는 사람이 인지하는 평균 음량을 dBFS 단위로 표시합니다(0 dBFS = 풀스케일).',
                            'zh': 'RMS (均方根) 反映人耳主观感知的平均响度（单位 dBFS，0 dBFS 为满刻度）。'},
 'spectrum.instantaneous_peak_sample_level_of_the_current_frame_nea': {'en': 'Instantaneous peak '
                                                                             'sample level of the '
                                                                             'current frame; near '
                                                                             '0.0 dBFS indicates '
                                                                             'clipping risk.',
                                                                       'ja': '現在フレームの瞬間最大ピークレベルです。0.0 '
                                                                             'dBFS '
                                                                             'に近いとクリッピングの恐れがあります。',
                                                                       'ko': '현재 프레임의 순간 최대 피크 '
                                                                             '레벨입니다. 0.0 dBFS에 '
                                                                             '가까우면 클리핑 위험이 있습니다.',
                                                                       'zh': '当前分析帧的瞬时最大采样振幅；若接近 '
                                                                             '0.0 dBFS '
                                                                             '说明信号逼近数字削波。'},
 'spectrum.live_analysis_layout': {'en': 'Live Analysis Layout',
                                   'ja': 'リアルタイム解析配置',
                                   'ko': '실시간 분석 레이아웃',
                                   'zh': '实时分析布局'},
 'spectrum.metric.fundamental_pitch': {'en': 'MAIN PITCH',
                                       'ja': '基本ピッチ',
                                       'ko': '기본 음고',
                                       'zh': '主音高'},
 'spectrum.metric.peak_caption': {'en': 'PEAK LEVEL', 'ja': 'ピークレベル', 'ko': '피크 레벨', 'zh': '峰值电平'},
 'spectrum.metric.ring_buffer': {'en': 'RING BUFFER',
                                 'ja': '履歴バッファ',
                                 'ko': '히스토리 버퍼',
                                 'zh': '历史缓冲'},
 'spectrum.metric.rms_caption': {'en': 'AVG LEVEL · RMS',
                                 'ja': '平均レベル · RMS',
                                 'ko': '평균 레벨 · RMS',
                                 'zh': '平均电平 · RMS'},
 'spectrum.peak_0_3_dbfs_clip_latch_indicator_click_to_clear': {'en': 'Peak > -0.3 dBFS Clip Latch '
                                                                      'Indicator (Click to clear)',
                                                                'ja': 'ピーク > -0.3 dBFS '
                                                                      'クリップラッチ表示（クリックで解除）',
                                                                'ko': '피크 > -0.3 dBFS 클리핑 래치 표시등 '
                                                                      '(클릭하여 해제)',
                                                                'zh': '峰值 > -0.3 dBFS 削波锁存灯（点击清除）'},
 'spectrum.pitch.bass_detail': {'en': 'Polyphonic · Bass Pitch ({v0:.1f} Hz)',
                                'ja': 'ポリフォニック · ベース音高 ({v0:.1f} Hz)',
                                'ko': '다성부 · 베이스 음고 ({v0:.1f} Hz)',
                                'zh': '多声部 · 显示低音 ({v0:.1f} Hz)'},
 'spectrum.pitch.bass_line': {'en': 'Bass {v0} {v1:+.0f}c',
                              'ja': 'ベース {v0} {v1:+.0f}c',
                              'ko': '베이스 {v0} {v1:+.0f}c',
                              'zh': '低音 {v0} {v1:+.0f}c'},
 'spectrum.pitch.hz_cents': {'en': '{v0:.1f} Hz  ·  {v1:+.1f} cents',
                             'ja': '{v0:.1f} Hz  ·  {v1:+.1f} cents',
                             'ko': '{v0:.1f} Hz  ·  {v1:+.1f} cents',
                             'zh': '{v0:.1f} Hz  ·  {v1:+.1f} cents'},
 'spectrum.pitch.polyphonic': {'en': 'Polyphonic', 'ja': 'ポリフォニック', 'ko': '다성부', 'zh': '多声部'},
 'spectrum.pitch.polyphonic_none': {'en': 'Polyphonic audio, no single fundamental',
                                    'ja': 'ポリフォニック音声（単一主音なし）',
                                    'ko': '다성부 오디오, 단일 주음 없음',
                                    'zh': '多声部音频，无单一主音'},
 'spectrum.pitch.waiting': {'en': 'Waiting for pitch...',
                            'ja': '有効なピッチ待機中',
                            'ko': '유효 음고 대기 중',
                            'zh': '等待有效音高'},
 'spectrum.polyphonic_audio_no_single_fundamental': {'en': 'Polyphonic audio, no single '
                                                           'fundamental',
                                                     'ja': 'ポリフォニック音声（単一主音なし）',
                                                     'ko': '다성부 오디오, 단일 주음 없음',
                                                     'zh': '多声部音频，无单一主音'},
 'spectrum.polyphonic_bass_pitch': {'en': 'Polyphonic · Bass Pitch (',
                                    'ja': 'ポリフォニック · ベース音高 (',
                                    'ko': '다성부 · 베이스 음고 (',
                                    'zh': '多声部 · 显示低音 ('},
 'spectrum.realtime_spectrum_waveform_analysis': {'en': 'Realtime Spectrum & Waveform Analysis',
                                                  'ja': 'リアルタイムスペクトル＆波形解析',
                                                  'ko': '실시간 스펙트럼 & 파형 분석',
                                                  'zh': '实时频谱与波形分析'},
 'spectrum.recent_spectrogram': {'en': 'Recent Spectrogram',
                                 'ja': '直近スペクトログラム',
                                 'ko': '최근 스펙트로그램',
                                 'zh': '最近时频图'},
 'spectrum.rms_level_60_to_0_dbfs': {'en': 'RMS level, -60 to 0 dBFS',
                                     'ja': 'RMS 信号レベル、-60 〜 0 dBFS',
                                     'ko': 'RMS 신호 레벨, -60 ~ 0 dBFS',
                                     'zh': 'RMS 信号电平，−60 到 0 dBFS'},
 'spectrum.rms_reflects_perceived_average_loudness_in_dbfs_0_dbfs_f': {'en': 'RMS reflects '
                                                                             'perceived average '
                                                                             'loudness in dBFS (0 '
                                                                             'dBFS = full scale).',
                                                                       'ja': 'RMS は聴感上の平均ラウドネスを '
                                                                             'dBFS で表します（0 dBFS '
                                                                             'がフルスケール）。',
                                                                       'ko': 'RMS는 사람이 느끼는 평균 음량을 '
                                                                             'dBFS 단위로 나타냅니다(0 '
                                                                             'dBFS = 최대치).',
                                                                       'zh': 'RMS (均方根) '
                                                                             '反映人耳主观感知的平均响度（单位 '
                                                                             'dBFS，0 dBFS 为满刻度）。'},
 'spectrum.spec.await_capture': {'en': 'Appears after capture starts',
                                 'ja': 'キャプチャ開始後に表示',
                                 'ko': '캡처 시작 후 표시',
                                 'zh': '开始捕获后显示'},
 'spectrum.tab.bands_and_spectrogram': {'en': 'Bands && Spectrogram',
                                        'ja': '帯域エネルギーとスペクトログラム',
                                        'ko': '대역 에너지 및 스펙트로그램',
                                        'zh': '频带能量与声谱图'},
 'spectrum.tab.waveform_and_fft': {'en': 'Waveform && FFT',
                                   'ja': '波形と FFT スペクトル',
                                   'ko': '파형 및 FFT 스펙트럼',
                                   'zh': '波形与 FFT 频谱'},
 'spectrum.time_s': {'en': 'Time (s)', 'ja': '時間 (秒)', 'ko': '시간 (초)', 'zh': '时间 (秒)'},
 'spectrum.time_s_2': {'en': 'Time (s)', 'ja': '時間 (s)', 'ko': '시간 (s)', 'zh': '时间 (s)'},
 'spectrum.toggle_waveform_auto_gain_vs_fixed_1_range': {'en': 'Toggle waveform auto-gain vs fixed '
                                                               '±1 range',
                                                         'ja': '波形のオートゲインと固定 ±1 範囲を切り替え',
                                                         'ko': '파형 자동 게인 / 고정 ±1 범위 전환',
                                                         'zh': '切换波形自动增益与固定 ±1 振幅范围'},
 'spectrum.tracks_the_dominant_fundamental_pitch_in_real_time_using': {'en': 'Tracks the dominant '
                                                                             'fundamental pitch in '
                                                                             'real time using YIN '
                                                                             '/ autocorrelation '
                                                                             '(note, Hz, cents).',
                                                                       'ja': 'YIN / '
                                                                             '自己相関アルゴリズムで現在の主要音高（音名・Hz・セント偏差）をリアルタイム追跡します。',
                                                                       'ko': 'YIN/자기상관 알고리즘으로 가장 '
                                                                             '뚜렷한 음고(음이름, Hz, 센트 '
                                                                             '편차)를 실시간 추적합니다.',
                                                                       'zh': '采用 YIN / '
                                                                             '自相关基频算法实时追踪当前最显著音高（显示音名、Hz '
                                                                             '频率与音分偏差 cents）。'},
 'spectrum.waiting_for_pitch': {'en': 'Waiting for pitch...',
                                'ja': '有効なピッチ待機中',
                                'ko': '유효 음고 대기 중',
                                'zh': '等待有效音高'},
 'spectrum.wave.auto_gain': {'en': 'Auto Gain', 'ja': 'オートゲイン', 'ko': '자동 게인', 'zh': '自动增益'},
 'spectrum.wave.fixed_range': {'en': 'Fixed ±1', 'ja': '固定 ±1', 'ko': '고정 ±1', 'zh': '固定 ±1'},
 'spectrum.waveform_fft': {'en': 'Waveform && FFT',
                           'ja': '波形と FFT スペクトル',
                           'ko': '파형 및 FFT 스펙트럼',
                           'zh': '波形与 FFT 频谱'}}
