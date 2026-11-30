import 'package:flutter/services.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../state/session.dart';
import '../widgets/common.dart';
import 'employer_posts.dart';

/// «عندك شغل؟»: post a job for free from the app. It is reviewed before anyone sees it.
class PostJobScreen extends StatefulWidget {
  const PostJobScreen({super.key});

  @override
  State<PostJobScreen> createState() => _PostJobScreenState();
}

class _PostJobScreenState extends State<PostJobScreen> {
  final _form = GlobalKey<FormState>();
  final _title = TextEditingController();
  final _employer = TextEditingController();
  final _phone = TextEditingController();
  final _email = TextEditingController();
  final _link = TextEditingController();
  final _salary = TextEditingController();
  final _shift = TextEditingController();
  final _details = TextEditingController();
  String _country = 'sy';
  String? _city;
  String? _education;
  int? _experience;
  bool _whatsapp = true;
  bool _quick = false;
  DateTime? _deadline;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final u = context.read<Session>().user;
    if (u != null) _country = u.profile.country;
  }

  @override
  void dispose() {
    for (final c in [_title, _employer, _phone, _email, _link, _salary, _shift, _details]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    setState(() => _error = null);
    if (!_form.currentState!.validate()) return;
    if (_phone.text.trim().isEmpty && _email.text.trim().isEmpty && _link.text.trim().isEmpty) {
      setState(() => _error = 'حط طريقة للتقديم: رقم، إيميل، أو رابط');
      return;
    }
    setState(() => _busy = true);
    final s = context.read<Session>();
    String? clean(TextEditingController c) => c.text.trim().isEmpty ? null : c.text.trim();
    try {
      final token = await s.repo.postJob({
        'country': _country,
        'title': _title.text.trim(),
        'employer': _employer.text.trim(),
        'city': _city,
        'phone': clean(_phone),
        'whatsapp': _whatsapp && _phone.text.trim().isNotEmpty,
        'email': clean(_email),
        'apply_url': clean(_link),
        'education': _education,
        'experience': _experience?.toString(),
        'kind': _quick ? 'quick' : 'formal',
        'salary': clean(_salary),
        'shift': clean(_shift),
        'deadline': _deadline?.toIso8601String().substring(0, 10),
        'details': _details.text.trim(),
      });
      await MyPostsStore.add(MyPost(
          token: token, title: _title.text.trim(), employer: _employer.text.trim(), created: DateTime.now().toIso8601String().substring(0, 10)));
      if (!mounted) return;
      setState(() => _busy = false); // no spinner behind the dialog
      await showDialog<void>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('وصلنا إعلانك ✓'),
          content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('رح نراجعه وبينزل بأسرع وقت. بتلاقيه بـ «إعلاناتي» وفيك تسكّره لما تلاقي حدا.'),
            const SizedBox(height: 12),
            const Text('رمز الإدارة (احتفظ فيه لتدير الإعلان من الموقع كمان):'),
            const SizedBox(height: 4),
            SelectableText(token, textDirection: TextDirection.ltr, style: const TextStyle(fontWeight: FontWeight.w700)),
          ]),
          actions: [
            TextButton(
              onPressed: () {
                Clipboard.setData(ClipboardData(text: token));
                toast(ctx, 'انسخ الرمز ✓');
              },
              child: const Text('انسخ الرمز'),
            ),
            FilledButton(onPressed: () => Navigator.pop(ctx), child: const Text('تمام')),
          ],
        ),
      );
      if (mounted) context.pushReplacement('/my-posts');
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final cfg = context.watch<Session>().config;
    final cities = cfg?.citiesByCountry[_country] ?? const <String>[];
    String? required(String? v) => (v ?? '').trim().isEmpty ? 'لازم' : null;
    const gap = SizedBox(height: 12);
    return Scaffold(
      appBar: AppBar(title: const Text('انشر إعلان شغل مجاناً'), actions: [
        TextButton(onPressed: () => context.push('/my-posts'), child: const Text('إعلاناتي')),
      ]),
      body: Form(
        key: _form,
        child: ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 120), children: [
          Text('مجاني بالكامل. منراجع كل إعلان قبل ما ينزل لنحمي الناس من النصب.',
              style: TextStyle(color: t.colorScheme.onSurfaceVariant)),
          gap,
          SegmentedButton<String>(
            segments: const [ButtonSegment(value: 'sy', label: Text('سوريا')), ButtonSegment(value: 'tr', label: Text('تركيا'))],
            selected: {_country},
            onSelectionChanged: (v) => setState(() {
              _country = v.first;
              _city = null;
            }),
          ),
          gap,
          TextFormField(controller: _title, maxLength: 120, decoration: const InputDecoration(labelText: 'شو الشغلة؟ *', hintText: 'مثلاً: محاسب، بائعة، سائق'), validator: required),
          TextFormField(controller: _employer, maxLength: 120, decoration: const InputDecoration(labelText: 'اسم الشركة أو المحل *'), validator: required),
          DropdownButtonFormField<String?>(
            key: ValueKey('city-$_country'),
            initialValue: _city,
            decoration: InputDecoration(labelText: _country == 'tr' ? 'الولاية' : 'المدينة'),
            items: [for (final c in cities) DropdownMenuItem(value: c, child: Text(c))],
            onChanged: (v) => setState(() => _city = v),
          ),
          const SizedBox(height: 20),
          Text('كيف بيقدّموا؟ (وحدة عالأقل)', style: t.textTheme.titleSmall),
          gap,
          TextFormField(
            controller: _phone,
            keyboardType: TextInputType.phone,
            textDirection: TextDirection.ltr,
            decoration: InputDecoration(labelText: 'رقم الموبايل', hintText: _country == 'tr' ? '05xx xxx xx xx' : '09xx xxx xxx'),
          ),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _whatsapp,
            onChanged: (v) => setState(() => _whatsapp = v ?? false),
            title: const Text('الرقم عليه واتساب'),
          ),
          TextFormField(
            controller: _email,
            keyboardType: TextInputType.emailAddress,
            textDirection: TextDirection.ltr,
            decoration: const InputDecoration(labelText: 'إيميل'),
            validator: (v) => (v ?? '').trim().isEmpty || v!.contains('@') ? null : 'الإيميل مو مزبوط',
          ),
          gap,
          TextFormField(
            controller: _link,
            keyboardType: TextInputType.url,
            textDirection: TextDirection.ltr,
            decoration: const InputDecoration(labelText: 'رابط فورم التقديم (اختياري)'),
          ),
          const SizedBox(height: 20),
          Text('تفاصيل (اختياري، بس بتجيب ناس أنسب)', style: t.textTheme.titleSmall),
          gap,
          DropdownButtonFormField<String?>(
            initialValue: _education,
            decoration: const InputDecoration(labelText: 'الشهادة المطلوبة'),
            items: [
              const DropdownMenuItem(value: null, child: Text('مو مهم')),
              for (final o in cfg?.education ?? const []) DropdownMenuItem(value: o.code, child: Text(o.label)),
            ],
            onChanged: (v) => setState(() => _education = v),
          ),
          gap,
          DropdownButtonFormField<int?>(
            initialValue: _experience,
            decoration: const InputDecoration(labelText: 'سنين الخبرة'),
            items: [
              const DropdownMenuItem(value: null, child: Text('مو مهم')),
              const DropdownMenuItem(value: 0, child: Text('بلا خبرة')),
              for (final y in [1, 2, 3, 5, 8]) DropdownMenuItem(value: y, child: Text('$y وأكتر')),
            ],
            onChanged: (v) => setState(() => _experience = v),
          ),
          gap,
          TextFormField(controller: _salary, maxLength: 60, decoration: const InputDecoration(labelText: 'الراتب', hintText: 'مثلاً: ٢٠٠٠٠٠٠ ل.س أو حسب الخبرة')),
          TextFormField(controller: _shift, maxLength: 60, decoration: const InputDecoration(labelText: 'الدوام', hintText: 'مثلاً: ٩ لـ ٥، دوام جزئي')),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _quick,
            onChanged: (v) => setState(() => _quick = v),
            title: const Text('شغل سريع / يومي'),
            subtitle: const Text('محل، مطعم، ورشة… مو وظيفة رسمية'),
          ),
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.event_outlined),
            title: Text(_deadline == null ? 'آخر موعد للتقديم (اختياري)' : 'آخر موعد: ${_deadline!.toIso8601String().substring(0, 10)}'),
            trailing: _deadline == null
                ? null
                : IconButton(tooltip: 'شيل التاريخ', icon: const Icon(Icons.close), onPressed: () => setState(() => _deadline = null)),
            onTap: () async {
              final now = DateTime.now();
              final d = await showDatePicker(
                  context: context, firstDate: now, lastDate: now.add(const Duration(days: 120)), initialDate: _deadline ?? now.add(const Duration(days: 14)));
              if (d != null) setState(() => _deadline = d);
            },
          ),
          TextFormField(
            controller: _details,
            minLines: 4,
            maxLines: 12,
            maxLength: 3000,
            decoration: const InputDecoration(labelText: 'شو المطلوب؟', hintText: 'كل شغلة بسطر: المهام، الشروط، المميزات', alignLabelWithHint: true),
          ),
        ]),
      ),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            if (_error != null) ...[ErrorBox(_error!), const SizedBox(height: 8)],
            FilledButton.icon(
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
              icon: _busy ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)) : const Icon(Icons.send),
              label: const Text('ابعت الإعلان للمراجعة'),
              onPressed: _busy ? null : _submit,
            ),
          ]),
        ),
      ),
    );
  }
}

/// «إعلاناتي»: the jobs posted from this phone, their status, and a button to close each.
class MyPostsScreen extends StatefulWidget {
  const MyPostsScreen({super.key});

  @override
  State<MyPostsScreen> createState() => _MyPostsScreenState();
}

class _MyPostsScreenState extends State<MyPostsScreen> {
  List<MyPost>? _posts;
  final Map<String, PostStatus?> _status = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final posts = await MyPostsStore.load();
    if (!mounted) return;
    setState(() => _posts = posts);
    final repo = context.read<Session>().repo;
    for (final p in posts) {
      try {
        final st = await repo.postStatus(p.token);
        if (mounted) setState(() => _status[p.token] = st);
      } catch (_) {
        if (mounted) setState(() => _status[p.token] = null);
      }
    }
  }

  Future<void> _close(MyPost p) async {
    if (!await confirm(context, 'تسكّر الإعلان؟', 'رح ينشال من لقيت وما حدا رح يقدّم عليه بعد هيك.', 'سكّره', danger: true)) return;
    if (!mounted) return;
    try {
      await context.read<Session>().repo.closePost(p.token);
      if (mounted) toast(context, 'تسكّر ✓ إن شاء الله لقيت الشخص المناسب');
      await _load();
    } catch (e) {
      if (mounted) toast(context, errorText(e), error: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final posts = _posts;
    return Scaffold(
      appBar: AppBar(title: const Text('إعلاناتي')),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => context.pushReplacement('/post'),
        icon: const Icon(Icons.add),
        label: const Text('إعلان جديد'),
      ),
      body: posts == null
          ? const Center(child: CircularProgressIndicator())
          : posts.isEmpty
              ? const MessageView(icon: Icons.campaign_outlined, title: 'ما نشرت شي من هالموبايل لسا')
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 96), children: [
                    for (final p in posts)
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.fromLTRB(14, 12, 14, 6),
                          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                            Text(p.title, style: t.textTheme.titleMedium),
                            Text('${p.employer} · ${p.created}', style: t.textTheme.bodySmall),
                            const SizedBox(height: 6),
                            Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 4, children: [
                              Chip(
                                label: Text(!_status.containsKey(p.token)
                                    ? '…'
                                    : _status[p.token]?.label ?? 'ما قدرنا نشوف حالته'),
                                visualDensity: VisualDensity.compact,
                              ),
                              if (_status[p.token]?.live == true)
                                TextButton(onPressed: () => context.push('/job/${_status[p.token]!.id}'), child: const Text('شوفه')),
                              if (_status[p.token] != null && !_status[p.token]!.closed)
                                TextButton(onPressed: () => _close(p), child: const Text('لقيت حدا، سكّره')),
                              if (_status[p.token]?.closed == true)
                                IconButton(
                                  tooltip: 'شيله من القائمة',
                                  icon: const Icon(Icons.delete_outline),
                                  onPressed: () async {
                                    await MyPostsStore.remove(p.token);
                                    _load();
                                  },
                                ),
                            ]),
                          ]),
                        ),
                      ),
                  ]),
                ),
    );
  }
}
