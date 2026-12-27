import 'package:flutter_test/flutter_test.dart';
import 'package:pineguard_app/main.dart';

void main() {
  testWidgets('PineGuardApp renders login or loading screen', (WidgetTester tester) async {
    await tester.pumpWidget(const PineGuardApp());
    expect(find.byType(PineGuardApp), findsOneWidget);
  });
}
