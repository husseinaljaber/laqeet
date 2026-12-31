import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../../core/api_client.dart';
import '../../state/session.dart';
import '../../widgets/common.dart';

/// The 6-digit code sent to the email at sign-up.
class VerifyScreen extends StatefulWidget {
  const VerifyScreen({super.key});

  @override
  State<VerifyScreen> createState() => _VerifyScreenState();
}

class _VerifyScreenState extends State<VerifyScreen> {
  final _code = TextEditingController();
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_busy) return; // the sixth digit already sent it
    final code = _code.text.trim();
    if (code.length != 6) {
      setState(() => _error = 'الرمز ٦ أرقام');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await context.read<Session>().verify(code);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final t = Theme.of(context);
    return FormPage(
      children: [
        const SizedBox(height: 12),
        Icon(Icons.mark_email_unread_outlined, size: 56, color: t.colorScheme.primary),
        const SizedBox(height: 16),
        Text('أكّد إيميلك', style: t.textTheme.headlineSmall, textAlign: TextAlign.center),
        const SizedBox(height: 8),
        Text.rich(
          TextSpan(children: [
            const TextSpan(text: 'بعتنا رمز من ٦ أرقام على\n'),
            TextSpan(text: s.user?.email ?? '', style: const TextStyle(fontWeight: FontWeight.w700)),
            const TextSpan(text: '\nإذا ما لقيته، شوف بمجلد الرسائل المزعجة (Spam).'),
          ]),
          textAlign: TextAlign.center,
          style: TextStyle(color: t.colorScheme.onSurfaceVariant, height: 1.6),
        ),
        const SizedBox(height: 24),
        TextField(
          controller: _code,
          autofocus: true,
          keyboardType: TextInputType.number,
          textAlign: TextAlign.center,
          textDirection: TextDirection.ltr,
          maxLength: 6,
          autofillHints: const [AutofillHints.oneTimeCode],
          inputFormatters: const [WesternDigits()],
          style: const TextStyle(fontSize: 28, letterSpacing: 12, fontWeight: FontWeight.w700),
          decoration: const InputDecoration(hintText: '••••••', counterText: '', semanticCounterText: 'رمز التأكيد'),
          onChanged: (v) {
            if (v.length == 6) _submit();
          },
        ),
        const SizedBox(height: 16),
        if (_error != null) ...[ErrorBox(_error!), const SizedBox(height: 12)],
        BusyButton(label: 'تأكيد', busy: _busy, onPressed: _submit),
        const SizedBox(height: 12),
        ResendButton(onSend: () async {
          await s.repo.resendVerification();
          _code.clear();
        }),
        TextButton(
          onPressed: () => s.logout(),
          child: const Text('الإيميل غلط؟ ارجع وسجّل بإيميل تاني'),
        ),
      ],
    );
  }
}
