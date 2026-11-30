import 'package:flutter/services.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/apply.dart';
import '../core/theme.dart';
import '../models/models.dart';
import '../state/session.dart';
import '../widgets/common.dart';
import '../widgets/job_card.dart';

/// Saved jobs grouped by where the person is with each: saved, applied, interview…
class SavedScreen extends StatefulWidget {
  const SavedScreen({super.key});

  @override
  State<SavedScreen> createState() => _SavedScreenState();
}

class _SavedScreenState extends State<SavedScreen> {
  List<SavedItem>? _items;
  String? _error;
  String? _stage; // null = all
  Set<int> _lastIds = {};
  final Set<int> _later = {}; // reminders put off until the app opens again
  late final Session _session = context.read<Session>();

  @override
  void initState() {
    super.initState();
    _session.addListener(_onSession);
    _load();
  }

  @override
  void dispose() {
    _session.removeListener(_onSession);
    super.dispose();
  }

  /// Saved somewhere else in the app: reload when the set of saved ids changes.
  void _onSession() {
    if (!_session.loggedIn) return;
    if (_session.savedIds.length != _lastIds.length || !_session.savedIds.containsAll(_lastIds)) _load();
  }

  Future<void> _load() async {
    if (!_session.loggedIn) return;
    _lastIds = {..._session.savedIds};
    try {
      final items = await _session.repo.saved();
      if (!mounted) return;
      setState(() {
        _items = items;
        _error = null;
        _lastIds = items.map((i) => i.jobId).toSet();
      });
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    return Scaffold(
      appBar: AppBar(title: const Text('محفوظاتي')),
      body: !s.loggedIn
          ? MessageView(
              icon: Icons.bookmark_border,
              title: 'احفظ الوظائف وتابع تقديماتك',
              body: 'اعمل حساب مجاني لتحفظ الوظائف وتعرف وين وصلت بكل وحدة.',
              action: 'اعمل حساب',
              onAction: () => context.push('/register'),
            )
          : _content(context, s),
    );
  }

  Widget _content(BuildContext context, Session s) {
    final items = _items;
    if (items == null) {
      return _error != null
          ? MessageView(icon: Icons.wifi_off_rounded, title: 'ما قدرنا نجيب محفوظاتك', body: _error, action: 'جرّب كمان مرة', onAction: _load)
          : const Center(child: CircularProgressIndicator());
    }
    if (items.isEmpty) {
      return RefreshIndicator(
        onRefresh: _load,
        child: ListView(children: const [
          SizedBox(height: 80),
          MessageView(icon: Icons.bookmark_add_outlined, title: 'لسا ما حفظت شي', body: 'اكبس على 🔖 بأي وظيفة لتنحفظ هون.'),
        ]),
      );
    }
    final stages = s.config?.stages ?? const <Option>[];
    final counts = <String, int>{};
    for (final i in items) {
      counts[i.stage] = (counts[i.stage] ?? 0) + 1;
    }
    final shown = _stage == null ? items : items.where((i) => i.stage == _stage).toList();
    final now = DateTime.now();
    final due = items.where((i) => i.followUpDue(now) && !_later.contains(i.jobId)).toList();
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(padding: const EdgeInsets.fromLTRB(16, 0, 16, 24), children: [
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(children: [
            ChoiceChip(label: Text('الكل (${items.length})'), selected: _stage == null, onSelected: (_) => setState(() => _stage = null)),
            for (final o in stages)
              if ((counts[o.code] ?? 0) > 0)
                Padding(
                  padding: const EdgeInsetsDirectional.only(start: 8),
                  child: ChoiceChip(
                    label: Text('${o.label} (${counts[o.code]})'),
                    selected: _stage == o.code,
                    onSelected: (_) => setState(() => _stage = o.code),
                  ),
                ),
          ]),
        ),
        const SizedBox(height: 12),
        for (final it in due.take(3))
          _FollowUpCard(
            item: it,
            onDone: (stage) async {
              try {
                await s.repo.setStage(it.jobId, stage); // 'applied' again restarts the week; 'rejected' closes it
              } catch (e) {
                if (context.mounted) toast(context, errorText(e), error: true);
                return;
              }
              await _load();
            },
            onLater: () => setState(() => _later.add(it.jobId)),
          ),
        for (final it in shown) ...[
          if (it.job != null)
            Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _StageBadge(label: s.config?.stageLabel(it.stage) ?? it.stage, stage: it.stage),
              const SizedBox(height: 6),
              JobCard(job: it.job!, onTap: () => context.push('/job/${it.jobId}', extra: it.job)),
            ])
          else
            Card(
              child: ListTile(
                leading: const Icon(Icons.hide_source),
                title: const Text('هالإعلان انشال'),
                trailing: IconButton(
                  tooltip: 'شيله',
                  icon: const Icon(Icons.delete_outline),
                  onPressed: () => toggleSave(context, it.jobId),
                ),
              ),
            ),
          const SizedBox(height: 10),
        ],
      ]),
    );
  }
}

/// «صرلك أسبوع قدّمت»: a ready follow-up message, then «تابعت» or «ما زبطت».
class _FollowUpCard extends StatelessWidget {
  const _FollowUpCard({required this.item, required this.onDone, required this.onLater});

  final SavedItem item;
  final Future<void> Function(String stage) onDone;
  final VoidCallback onLater;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final s = context.read<Session>();
    final job = item.job!;
    final msgs = ApplyMessages(job, s.user);
    final days = DateTime.now().difference(item.updatedAt!).inDays;
    final wa = msgs.followUpWhatsappUri();
    final email = msgs.followUpEmailUri();
    Future<void> send(Uri uri) async {
      final ok = await launchUrl(uri, mode: LaunchMode.externalApplication);
      if (ok) await onDone('applied');
    }

    return Card(
      color: t.colorScheme.tertiaryContainer,
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            Icon(Icons.schedule_send_outlined, color: t.colorScheme.onTertiaryContainer),
            const SizedBox(width: 8),
            Expanded(
              child: Text('صرلك $days يوم قدّمت على «${job.title}»${job.employer == null ? '' : ' عند ${job.employer}'}. ردّوا عليك؟',
                  style: t.textTheme.titleSmall?.copyWith(color: t.colorScheme.onTertiaryContainer)),
            ),
          ]),
          const SizedBox(height: 6),
          Text('رسالة متابعة قصيرة بتفرق كتير. جهّزناها إلك:', style: TextStyle(color: t.colorScheme.onTertiaryContainer)),
          const SizedBox(height: 8),
          if (wa != null)
            FilledButton.icon(
              style: FilledButton.styleFrom(backgroundColor: AppColors.whatsapp, foregroundColor: Colors.white),
              icon: const Icon(Icons.chat),
              label: const Text('ابعت متابعة عالواتساب'),
              onPressed: () => send(wa),
            )
          else if (email != null)
            FilledButton.icon(icon: const Icon(Icons.email_outlined), label: const Text('ابعت إيميل متابعة'), onPressed: () => send(email))
          else
            FilledButton.tonalIcon(
              icon: const Icon(Icons.copy),
              label: const Text('انسخ رسالة المتابعة'),
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: msgs.followUp));
                if (context.mounted) toast(context, 'انسخت ✓ ابعتها من نفس المكان اللي قدّمت منه');
              },
            ),
          Wrap(alignment: WrapAlignment.spaceBetween, children: [
            TextButton(onPressed: () => onDone('applied'), child: const Text('تابعت ✓')),
            TextButton(onPressed: () => onDone('interview'), child: const Text('عزموني لمقابلة 🎉')),
            TextButton(onPressed: () => onDone('rejected'), child: const Text('ما زبطت')),
            TextButton(onPressed: onLater, child: const Text('بعدين')),
          ]),
        ]),
      ),
    );
  }
}

class _StageBadge extends StatelessWidget {
  const _StageBadge({required this.label, required this.stage});

  final String label;
  final String stage;

  @override
  Widget build(BuildContext context) {
    final c = switch (stage) {
      'applied' => Colors.blue,
      'interview' => Colors.purple,
      'offered' => Colors.green,
      'rejected' => Colors.grey,
      _ => Theme.of(context).colorScheme.primary,
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
      decoration: BoxDecoration(color: c.withValues(alpha: 0.14), borderRadius: BorderRadius.circular(999)),
      child: Text(label, style: TextStyle(color: c, fontWeight: FontWeight.w700, fontSize: 12)),
    );
  }
}
