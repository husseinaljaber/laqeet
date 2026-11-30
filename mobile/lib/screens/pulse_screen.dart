import 'dart:math' as math;

import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../models/pulse.dart';
import '../state/session.dart';
import '../widgets/common.dart';

/// «نبض السوق». Tapping a job title returns it, so the jobs list searches for it.
class PulseScreen extends StatefulWidget {
  const PulseScreen({super.key});

  @override
  State<PulseScreen> createState() => _PulseScreenState();
}

class _PulseScreenState extends State<PulseScreen> {
  String _country = 'sy';
  String? _city;
  Pulse? _p;
  Object? _error;
  int _gen = 0;

  @override
  void initState() {
    super.initState();
    final u = context.read<Session>().user;
    if (u != null) _country = u.profile.country;
    _load();
  }

  Future<void> _load() async {
    final gen = ++_gen;
    setState(() => _error = null);
    try {
      final p = await context.read<Session>().repo.pulse(country: _country, city: _city);
      if (mounted && gen == _gen) setState(() => _p = p);
    } catch (e) {
      if (mounted && gen == _gen) setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final cfg = context.watch<Session>().config;
    final cities = cfg?.citiesByCountry[_country] ?? const <String>[];
    final p = _p;
    return Scaffold(
      appBar: AppBar(title: const Text('نبض السوق')),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.fromLTRB(16, 4, 16, 32), children: [
          SegmentedButton<String>(
            segments: const [ButtonSegment(value: 'sy', label: Text('سوريا')), ButtonSegment(value: 'tr', label: Text('تركيا'))],
            selected: {_country},
            onSelectionChanged: (v) {
              setState(() {
                _country = v.first;
                _city = null;
                _p = null;
              });
              _load();
            },
          ),
          const SizedBox(height: 10),
          DropdownButtonFormField<String?>(
            key: ValueKey(_country),
            initialValue: _city,
            decoration: InputDecoration(labelText: _country == 'tr' ? 'الولاية' : 'المدينة', isDense: true),
            items: [
              const DropdownMenuItem(value: null, child: Text('الكل')),
              for (final c in cities) DropdownMenuItem(value: c, child: Text(c)),
            ],
            onChanged: (v) {
              setState(() => _city = v);
              _load();
            },
          ),
          const SizedBox(height: 14),
          if (_error != null && p == null)
            MessageView(icon: Icons.cloud_off, title: errorText(_error!), action: 'جرّب كمان مرة', onAction: _load)
          else if (p == null)
            const Padding(padding: EdgeInsets.all(48), child: Center(child: CircularProgressIndicator()))
          else if (p.total == 0)
            const MessageView(icon: Icons.search_off, title: 'ما في إعلانات كفاية هون لنحكي عن السوق')
          else ...[
            Row(children: [
              _Stat('${p.openNow}', 'شغلة مفتوحة هلّق'),
              const SizedBox(width: 8),
              _Stat('${p.total}', 'إعلان بآخر ٦ شهور'),
              const SizedBox(width: 8),
              _Stat('${p.remoteOpen}', 'عن بعد'),
            ]),
            _Title('شو المجالات المطلوبة أكتر؟',
                sub: p.paceDay == null ? 'السهم: هالشهر قدّ الشهر الماضي' : 'السهم: أول ${p.paceDay} يوم من هالشهر قدّ نفس الأيام من الشهر الماضي'),
            _Bars([
              for (final f in p.fields)
                _Bar(f.label, f.total, trailing: _Change(f.change)),
            ]),
            _Title('أكتر شغلات انطلبت', sub: 'دوس على أي وحدة لتشوف إعلاناتها'),
            Wrap(spacing: 6, runSpacing: 6, children: [
              for (final x in p.titles.take(12))
                ActionChip(
                  label: Text('${x.label} · ${x.count}'),
                  onPressed: () => context.canPop() ? context.pop(x.label) : null,
                ),
            ]),
            if (_city == null && p.cities.isNotEmpty) ...[
              _Title(_country == 'tr' ? 'وين في شغل أكتر؟ (الولايات)' : 'وين في شغل أكتر؟'),
              _Bars([for (final c in p.cities.take(8)) _Bar(c.label, c.count)]),
            ],
            _Title('شو الشهادة المطلوبة؟'),
            _Bars([for (final e in p.education.take(7)) _Bar(e.label, e.count)]),
            if (p.experience.isNotEmpty) ...[
              _Title('كم سنة خبرة بيطلبوا؟'),
              _Bars([
                for (final k in const ['0-2', '3-4', '5+', 'unknown'])
                  if ((p.experience[k] ?? 0) > 0)
                    _Bar(const {'0-2': 'من صفر لسنتين', '3-4': '٣ لـ ٤ سنين', '5+': '٥ سنين وأكتر', 'unknown': 'مو مذكورة'}[k]!,
                        p.experience[k]!),
              ]),
            ],
            const SizedBox(height: 12),
            Text('الأرقام من الإعلانات اللي جمعها لقيت، مو من كل السوق.',
                style: t.textTheme.bodySmall?.copyWith(color: t.colorScheme.onSurfaceVariant), textAlign: TextAlign.center),
          ],
        ]),
      ),
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat(this.value, this.label);
  final String value, label;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Expanded(
      child: Card(
        margin: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 14, horizontal: 6),
          child: Column(children: [
            Text(value, style: t.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w700, color: t.colorScheme.primary)),
            const SizedBox(height: 2),
            Text(label, style: t.textTheme.bodySmall, textAlign: TextAlign.center),
          ]),
        ),
      ),
    );
  }
}

class _Title extends StatelessWidget {
  const _Title(this.text, {this.sub});
  final String text;
  final String? sub;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 22, bottom: 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(text, style: t.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
        if (sub != null) Text(sub!, style: t.textTheme.bodySmall?.copyWith(color: t.colorScheme.onSurfaceVariant)),
      ]),
    );
  }
}

class _Bar {
  const _Bar(this.label, this.value, {this.trailing});
  final String label;
  final int value;
  final Widget? trailing;
}

class _Bars extends StatelessWidget {
  const _Bars(this.bars);
  final List<_Bar> bars;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final top = bars.fold<int>(1, (m, b) => math.max(m, b.value));
    return Column(children: [
      for (final b in bars)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: Row(children: [
            SizedBox(width: 128, child: Text(b.label, maxLines: 2, overflow: TextOverflow.ellipsis, style: t.textTheme.bodyMedium)),
            Expanded(
              child: ClipRRect(
                borderRadius: BorderRadius.circular(6),
                child: LinearProgressIndicator(
                  value: b.value / top,
                  minHeight: 14,
                  backgroundColor: t.colorScheme.surfaceContainerHighest,
                  semanticsLabel: b.label,
                  semanticsValue: '${b.value}',
                ),
              ),
            ),
            SizedBox(width: 46, child: Text('${b.value}', textAlign: TextAlign.end, style: t.textTheme.bodySmall)),
            ?b.trailing,
          ]),
        ),
    ]);
  }
}

class _Change extends StatelessWidget {
  const _Change(this.change);
  final int? change;

  @override
  Widget build(BuildContext context) {
    final c = change;
    if (c == null) return const SizedBox(width: 44);
    final up = c > 0;
    final color = c == 0 ? Colors.grey : (up ? const Color(0xFF1B8A5A) : const Color(0xFFC0392B));
    return SizedBox(
      width: 44,
      child: Row(mainAxisAlignment: MainAxisAlignment.end, children: [
        Icon(c == 0 ? Icons.remove : (up ? Icons.arrow_upward : Icons.arrow_downward), size: 14, color: color),
        Text('${c.abs()}', style: TextStyle(fontSize: 11, color: color)),
      ]),
    );
  }
}
