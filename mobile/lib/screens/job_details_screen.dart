import 'package:flutter/services.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/api_client.dart';
import '../core/apply.dart';
import '../core/format.dart';
import '../core/theme.dart';
import '../cv/cv.dart';
import '../cv/cv_screen.dart';
import '../models/models.dart';
import '../state/session.dart';
import '../widgets/common.dart';
import '../widgets/job_card.dart';

class JobDetailsScreen extends StatefulWidget {
  const JobDetailsScreen({super.key, required this.id, this.initial});

  final int id;
  final Job? initial;

  @override
  State<JobDetailsScreen> createState() => _JobDetailsScreenState();
}

class _JobDetailsScreenState extends State<JobDetailsScreen> {
  late Job? _job = widget.initial;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final j = await context.read<Session>().repo.job(widget.id);
      if (mounted) setState(() => _job = j);
    } on ApiException catch (e) {
      if (mounted && _job == null) setState(() => _error = e.status == 404 ? 'هالإعلان انشال أو مو موجود' : e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final job = _job;
    return Scaffold(
      appBar: AppBar(
        actions: job == null
            ? null
            : [
                IconButton(tooltip: 'شارك', icon: const Icon(Icons.share_outlined), onPressed: () => _share(job)),
                PopupMenuButton<String>(
                  tooltip: 'المزيد',
                  onSelected: (v) => v == 'report' ? _report(job) : null,
                  itemBuilder: (_) => const [
                    PopupMenuItem(value: 'report', child: ListTile(leading: Icon(Icons.flag_outlined), title: Text('بلّغ عن الإعلان'))),
                  ],
                ),
              ],
      ),
      body: job == null
          ? (_error != null
              ? MessageView(icon: Icons.error_outline, title: _error!, action: 'جرّب كمان مرة', onAction: _load)
              : const Center(child: CircularProgressIndicator()))
          : _Details(job: job),
      bottomNavigationBar: job == null ? null : _ApplyBar(job: job),
    );
  }

  void _share(Job job) {
    final base = context.read<Session>().repo.api.webBase;
    SharePlus.instance.share(ShareParams(text: '${job.title}${job.employer == null ? '' : ' — ${job.employer}'}\n$base/j/${job.id}'));
  }

  Future<void> _report(Job job) async {
    final reason = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const Padding(padding: EdgeInsets.only(bottom: 8), child: Text('شو المشكلة بهالإعلان؟', style: TextStyle(fontWeight: FontWeight.w700))),
          for (final (code, label) in const [
            ('scam', 'نصب أو طلبوا مصاري'),
            ('expired', 'الوظيفة انتهت'),
            ('wrong', 'المعلومات غلط'),
            ('not_job', 'مو إعلان شغل'),
          ])
            ListTile(title: Text(label), onTap: () => Navigator.pop(ctx, code)),
        ]),
      ),
    );
    if (reason == null || !mounted) return;
    try {
      await context.read<Session>().repo.report(job.id, reason);
      if (mounted) toast(context, 'شكراً، وصلنا البلاغ ومنراجعه');
    } catch (e) {
      if (mounted) toast(context, errorText(e), error: true);
    }
  }
}

class _Details extends StatelessWidget {
  const _Details({required this.job});

  final Job job;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final s = context.watch<Session>();
    final cfg = s.config;
    final fit = fitFor(job, s.user, cfg);
    final where = job.cities.isNotEmpty ? job.cities.join('، ') : job.placeName;
    final facts = <(IconData, String, String)>[
      (Icons.school_outlined, 'الشهادة', job.education == null ? 'مو مذكورة' : (cfg?.educationLabel(job.education) ?? '')),
      (Icons.timeline, 'الخبرة', job.experience == null ? 'مو مذكورة' : (job.experience == 0 ? 'بلا خبرة' : '${job.experience}+ سنين')),
      if (job.salary != null && job.salary!.trim().isNotEmpty) (Icons.payments_outlined, 'الراتب', job.salary!),
      if (job.shift != null && job.shift!.trim().isNotEmpty) (Icons.schedule, 'الدوام', job.shift!),
      if (job.gender != null) (Icons.person_outline, 'مطلوب', job.gender == 'female' ? 'إناث' : (job.gender == 'male' ? 'ذكور' : job.gender!)),
      if (job.ageMin != null || job.ageMax != null)
        (Icons.cake_outlined, 'العمر', [if (job.ageMin != null) 'من ${job.ageMin}', if (job.ageMax != null) 'لـ ${job.ageMax}'].join(' ')),
      (Icons.apartment_outlined, 'الجهة', job.sector == 'gov' ? 'حكومية' : (job.sector == 'ngo' ? 'منظمة' : 'قطاع خاص')),
    ];
    final summary = (job.summary ?? '').trim();
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 720),
        child: ListView(padding: const EdgeInsets.fromLTRB(16, 4, 16, 32), children: [
          // ---- header
          Card(
            child: Padding(
              padding: const EdgeInsets.all(18),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Wrap(spacing: 6, runSpacing: 6, children: [
                  if (isNew(job.postedAt)) const Tag('جديدة', icon: Icons.fiber_new_outlined, color: AppColors.mint),
                  if (job.official) const Tag('رسمية', icon: Icons.verified_outlined, color: AppColors.green),
                  if (job.sector == 'ngo') const Tag('منظمة', icon: Icons.public),
                  if (job.sector == 'gov' && !job.official) const Tag('حكومي', icon: Icons.account_balance_outlined),
                ]),
                const SizedBox(height: 10),
                SelectableText(job.title, style: t.textTheme.headlineSmall?.copyWith(height: 1.35)),
                if (job.titleAr != null) TitleAr(job.titleAr!, large: true),
                const SizedBox(height: 12),
                _IconLine(Icons.apartment_outlined, job.employer ?? 'المعلن مو مذكور بالإعلان',
                    style: t.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w600)),
                _IconLine(Icons.place_outlined, where, style: t.textTheme.bodyLarge?.copyWith(color: t.colorScheme.onSurfaceVariant)),
                const SizedBox(height: 12),
                JobDates(job: job),
              ]),
            ),
          ),
          if (fit != Fit.unknown) ...[
            const SizedBox(height: 12),
            _FitBanner(fit: fit, need: cfg!.educationLabel(job.education), have: cfg.educationLabel(s.user!.profile.education)),
          ],
          // ---- facts in a grid
          const SizedBox(height: 12),
          LayoutBuilder(builder: (context, c) {
            final w = (c.maxWidth - 10) / 2;
            return Wrap(spacing: 10, runSpacing: 10, children: [
              for (final (icon, label, value) in facts)
                SizedBox(width: w, child: _FactTile(icon: icon, label: label, value: value)),
            ]);
          }),
          if (summary.isNotEmpty && summary != job.title) _Section('عن الوظيفة', SelectableText(summary, style: const TextStyle(height: 1.8, fontSize: 15.5))),
          if (job.tasks.isNotEmpty) _Section('المهام', _Bullets(items: job.tasks)),
          if (job.skills.isNotEmpty) _Section('المطلوب', _Bullets(items: job.skills)),
          if (job.places.length > 1) _Section('قدّم حسب محافظتك', _Places(job: job)),
          _Section('كيف بقدّم؟', _ApplySection(job: job)),
          if (s.isSaved(job.id)) ...[const SizedBox(height: 12), _StagePicker(jobId: job.id)],
          const SizedBox(height: 16),
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(color: AppColors.warn.withValues(alpha: 0.08), borderRadius: BorderRadius.circular(12)),
            child: const Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Icon(Icons.shield_outlined, color: AppColors.warn, size: 20),
              SizedBox(width: 10),
              Expanded(child: Text('انتبه: الشغل الحقيقي ما بيطلب منك مصاري لتتوظف. إذا حدا طلب رسوم أو تحويل، لا تدفع وبلّغ عن الإعلان.')),
            ]),
          ),
          if (job.country == 'tr') ...[
            const SizedBox(height: 12),
            Card(
              child: ListTile(
                leading: const Icon(Icons.gavel_outlined),
                title: const Text('سوري وبدك تشتغل بتركيا؟'),
                subtitle: const Text('شو تغيّر بقواعد إذن العمل، وكيف تحمي حقك (التأمين SGK)'),
                trailing: const Icon(Icons.open_in_new, size: 18),
                onTap: () => launchUrl(Uri.parse('${s.repo.api.webBase}/turkey-work.html'), mode: LaunchMode.externalApplication),
              ),
            ),
          ],
          if (job.sources.isNotEmpty && (job.official || !job.canApply))
            _Section(
              'المصدر',
              Column(children: [
                for (final src in job.sources)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    dense: true,
                    leading: const Icon(Icons.link, size: 20),
                    title: Text(src.label),
                    onTap: src.url.startsWith('http') ? () => launchUrl(Uri.parse(src.url), mode: LaunchMode.externalApplication) : null,
                  ),
              ]),
            ),
          _Similar(job: job),
        ]),
      ),
    );
  }
}

class _IconLine extends StatelessWidget {
  const _IconLine(this.icon, this.text, {this.style});

  final IconData icon;
  final String text;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Padding(padding: const EdgeInsets.only(top: 2), child: Icon(icon, size: 22, color: Theme.of(context).colorScheme.primary)),
          const SizedBox(width: 10),
          Expanded(child: Text(text, style: style)),
        ]),
      );
}

class _FactTile extends StatelessWidget {
  const _FactTile({required this.icon, required this.label, required this.value});

  final IconData icon;
  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: t.colorScheme.surface,
        border: Border.all(color: t.colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Icon(icon, size: 20, color: t.colorScheme.primary),
        const SizedBox(width: 8),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label, style: t.textTheme.bodySmall?.copyWith(color: t.colorScheme.onSurfaceVariant)),
            const SizedBox(height: 2),
            Text(value, style: t.textTheme.bodyMedium?.copyWith(fontWeight: FontWeight.w700), maxLines: 3, overflow: TextOverflow.ellipsis),
          ]),
        ),
      ]),
    );
  }
}

class _Section extends StatelessWidget {
  const _Section(this.title, this.child);

  final String title;
  final Widget child;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(top: 22),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Text(title, style: Theme.of(context).textTheme.titleLarge),
          const SizedBox(height: 10),
          child,
        ]),
      );
}

/// «وظائف مشابهة» under the details.
class _Similar extends StatefulWidget {
  const _Similar({required this.job});

  final Job job;

  @override
  State<_Similar> createState() => _SimilarState();
}

class _SimilarState extends State<_Similar> {
  late final Future<List<Job>> _future = context.read<Session>().repo.similar(widget.job.id).catchError((_) => <Job>[]);

  @override
  Widget build(BuildContext context) => FutureBuilder<List<Job>>(
        future: _future,
        builder: (context, snap) {
          final jobs = snap.data ?? const <Job>[];
          if (snap.connectionState != ConnectionState.done) {
            return const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator()));
          }
          if (jobs.isEmpty) return const SizedBox.shrink();
          return _Section(
            'وظائف مشابهة',
            Column(children: [
              for (final j in jobs) ...[
                JobCard(job: j, onTap: () => context.push('/job/${j.id}', extra: j)),
                const SizedBox(height: 10),
              ],
            ]),
          );
        },
      );
}

/// Always visible at the bottom: the quickest way to apply, and save.
class _ApplyBar extends StatelessWidget {
  const _ApplyBar({required this.job});

  final Job job;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final s = context.watch<Session>();
    final msgs = ApplyMessages(job, s.user, educationLabel: s.user == null ? null : s.config?.educationLabel(s.user!.profile.education));
    final wa = msgs.whatsappUri(), site = msgs.siteUri(), email = msgs.emailUri();
    final laqeet = job.laqeetApply ? Uri.parse('${s.repo.api.webBase}/j/${job.id}') : null;
    final phone = job.phones.isEmpty ? null : Uri(scheme: 'tel', path: job.phones.first.replaceAll(RegExp(r'[^\d+]'), ''));
    final (label, icon, uri, method, color) = laqeet != null
        ? ('قدّم بلقيت', Icons.send_outlined, laqeet, 'laqeet', t.colorScheme.primary)
        : wa != null
        ? ('قدّم عالواتساب', Icons.chat, wa, 'whatsapp', AppColors.whatsapp)
        : site != null
            ? ('قدّم من الرابط', Icons.open_in_new, site, 'site', t.colorScheme.primary)
            : email != null
                ? ('قدّم بالإيميل', Icons.email_outlined, email, 'email', t.colorScheme.primary)
                : phone != null
                    ? ('اتصل', Icons.call, phone, 'call', t.colorScheme.primary)
                    : ('', Icons.info_outline, null, '', t.colorScheme.primary);
    final saved = s.isSaved(job.id);
    return SafeArea(
      top: false,
      child: Container(
        padding: const EdgeInsets.fromLTRB(16, 10, 16, 10),
        decoration: BoxDecoration(color: t.colorScheme.surface, border: Border(top: BorderSide(color: t.colorScheme.outlineVariant))),
        child: Row(children: [
          Expanded(
            child: uri == null
                ? Text('شوف المصدر لتعرف كيف تقدّم', style: TextStyle(color: t.colorScheme.onSurfaceVariant))
                : FilledButton.icon(
                    style: FilledButton.styleFrom(backgroundColor: color, foregroundColor: Colors.white),
                    icon: Icon(icon),
                    label: Text(label),
                    onPressed: () => applyVia(context, job, uri, method),
                  ),
          ),
          const SizedBox(width: 10),
          IconButton.outlined(
            tooltip: saved ? 'شيل من المحفوظات' : 'احفظ',
            iconSize: 26,
            style: IconButton.styleFrom(minimumSize: const Size(52, 52)),
            icon: Icon(saved ? Icons.bookmark : Icons.bookmark_border, color: saved ? t.colorScheme.primary : null),
            onPressed: () => toggleSave(context, job.id),
          ),
        ]),
      ),
    );
  }
}

/// Open WhatsApp / mail / dialer / link, count it anonymously, and mark the job «قدّمت» for logged-in people.
Future<void> applyVia(BuildContext context, Job job, Uri uri, String method) async {
  final s = context.read<Session>();
  s.repo.countApply(method, null);
  final ok = await launchUrl(uri, mode: LaunchMode.externalApplication);
  if (!ok && context.mounted) toast(context, 'ما قدرنا نفتح الرابط', error: true);
  if (ok) await s.markApplied(job.id);
}

class _FitBanner extends StatelessWidget {
  const _FitBanner({required this.fit, required this.need, required this.have});

  final Fit fit;
  final String need;
  final String have;

  @override
  Widget build(BuildContext context) {
    final good = fit == Fit.match;
    final c = good ? AppColors.good : AppColors.warn;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(color: c.withValues(alpha: 0.10), borderRadius: BorderRadius.circular(12)),
      child: Row(children: [
        Icon(good ? Icons.check_circle : Icons.info_outline, color: c),
        const SizedBox(width: 10),
        Expanded(
          child: Text(
            good ? 'هالوظيفة على قد شهادتك ($have)' : 'بتطلب $need، وإنت معك $have. فيك تقدّم إذا عندك خبرة قوية.',
            style: TextStyle(color: c, fontWeight: FontWeight.w600),
          ),
        ),
      ]),
    );
  }
}

class _Bullets extends StatelessWidget {
  const _Bullets({required this.items});

  final List<String> items;

  @override
  Widget build(BuildContext context) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        for (final i in items)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Padding(padding: const EdgeInsets.only(top: 9), child: Icon(Icons.circle, size: 6, color: Theme.of(context).colorScheme.primary)),
              const SizedBox(width: 10),
              Expanded(child: Text(i, style: const TextStyle(height: 1.7, fontSize: 15))),
            ]),
          ),
      ]);
}

/// WhatsApp with a ready message, call, email with a ready letter, or the ad's own link.
class _ApplySection extends StatelessWidget {
  const _ApplySection({required this.job});

  final Job job;

  Future<void> _go(BuildContext context, Uri uri, String method) => applyVia(context, job, uri, method);

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final s = context.watch<Session>();
    final msgs = ApplyMessages(job, s.user, educationLabel: s.user == null ? null : s.config?.educationLabel(s.user!.profile.education));
    final wa = msgs.whatsappUri();
    final email = msgs.emailUri();
    final site = msgs.siteUri();
    final calls = job.phones.take(2).toList();
    final nothing = !job.laqeetApply && wa == null && email == null && site == null && calls.isEmpty;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      if (nothing)
        Text('ما في طريقة تقديم واضحة بالإعلان. شوف المصدر تحت.', style: TextStyle(color: t.colorScheme.onSurfaceVariant)),
      if (job.laqeetApply) ...[
        FilledButton.icon(
          icon: const Icon(Icons.send_outlined),
          label: const Text('قدّم بلقيت (بلا واتساب ولا إيميل)'),
          onPressed: () => _go(context, Uri.parse('${s.repo.api.webBase}/j/${job.id}'), 'laqeet'),
        ),
        const SizedBox(height: 8),
      ],
      if (wa != null) ...[
        FilledButton.icon(
          style: FilledButton.styleFrom(backgroundColor: AppColors.whatsapp, foregroundColor: Colors.white),
          icon: const Icon(Icons.chat),
          label: const Text('قدّم عالواتساب (الرسالة جاهزة)'),
          onPressed: () => _go(context, wa, 'whatsapp'),
        ),
        const SizedBox(height: 8),
      ],
      if (email != null) ...[
        FilledButton.tonalIcon(
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(50)),
          icon: const Icon(Icons.email_outlined),
          label: Text('ابعت إيميل: ${job.email}', overflow: TextOverflow.ellipsis),
          onPressed: () => _go(context, email, 'email'),
        ),
        const SizedBox(height: 8),
      ],
      if (site != null) ...[
        OutlinedButton.icon(
          icon: const Icon(Icons.open_in_new),
          label: const Text('قدّم من رابط الإعلان'),
          onPressed: () => _go(context, site, 'site'),
        ),
        if (job.requiresAccount)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text('هالموقع بيطلب تعمل حساب عنده لتقدّم.', style: t.textTheme.bodySmall),
          ),
        const SizedBox(height: 8),
      ],
      for (final p in calls) ...[
        OutlinedButton.icon(
          icon: const Icon(Icons.call_outlined),
          label: Text('اتصل: $p', textDirection: TextDirection.ltr),
          onPressed: () => _go(context, Uri(scheme: 'tel', path: p.replaceAll(RegExp(r'[^\d+]'), '')), 'call'),
        ),
        const SizedBox(height: 8),
      ],
      if (wa != null || email != null)
        TextButton.icon(
          icon: const Icon(Icons.copy, size: 18),
          label: const Text('انسخ رسالة التقديم'),
          onPressed: () async {
            await Clipboard.setData(ClipboardData(text: wa != null ? msgs.whatsapp : msgs.emailBody));
            if (context.mounted) toast(context, 'انسخت ✓');
          },
        ),
      const _CvButton(),
      if (!s.loggedIn)
        TextButton(
          onPressed: () => context.push('/register'),
          child: const Text('اعمل حساب لتنكتب الرسالة باسمك وتتابع تقديماتك'),
        ),
    ]);
  }
}

/// «ابعت سيرتي»: the CV saved on this phone as a PDF, or a way to write one.
class _CvButton extends StatefulWidget {
  const _CvButton();

  @override
  State<_CvButton> createState() => _CvButtonState();
}

class _CvButtonState extends State<_CvButton> {
  bool _busy = false;

  Future<void> _tap() async {
    final cv = await CvStore.load();
    if (!mounted) return;
    if (cv == null || cv.isEmpty) {
      context.push('/cv');
      return;
    }
    setState(() => _busy = true);
    try {
      await shareCv(cv);
    } catch (_) {
      if (mounted) toast(context, 'ما زبط نطلّع الملف، جرّب كمان مرة', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => TextButton.icon(
        icon: _busy
            ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
            : const Icon(Icons.picture_as_pdf_outlined, size: 18),
        label: const Text('ابعت سيرتي الذاتية PDF'),
        onPressed: _busy ? null : _tap,
      );
}

/// Where the person is with this job: saved → applied → interview → offer / no.
class _StagePicker extends StatelessWidget {
  const _StagePicker({required this.jobId});

  final int jobId;

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('وين وصلت بهالوظيفة؟', style: Theme.of(context).textTheme.titleSmall),
          const SizedBox(height: 10),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final o in s.config?.stages ?? const <Option>[])
              ChoiceChip(
                label: Text(o.label),
                selected: s.stages[jobId] == o.code,
                onSelected: (_) async {
                  try {
                    await s.setStage(jobId, o.code);
                  } catch (e) {
                    if (context.mounted) toast(context, errorText(e), error: true);
                  }
                },
              ),
          ]),
        ]),
      ),
    );
  }
}

/// One ministry call with a vacancy in each governorate: every place opens its own official form.
class _Places extends StatelessWidget {
  const _Places({required this.job});

  final Job job;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Card(
      clipBehavior: Clip.antiAlias,
      child: Column(children: [
        for (final p in job.places)
          ListTile(
            title: Text(p.place, style: const TextStyle(fontWeight: FontWeight.w600)),
            subtitle: Text.rich(TextSpan(children: [
              if (p.count != null) TextSpan(text: 'المطلوب: ${p.count} · '),
              TextSpan(text: '\u2066${p.code}\u2069'),
            ]), style: t.textTheme.bodySmall),
            trailing: const Icon(Icons.open_in_new, size: 18),
            onTap: () => applyVia(context, job, Uri.parse(p.url), 'site'),
          ),
      ]),
    );
  }
}
