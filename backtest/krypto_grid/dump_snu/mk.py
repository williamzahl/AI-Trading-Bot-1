s=open('/home/user/ai-trading-bot-1/mt5/WZ_DCA.mq5',encoding='utf-8-sig').read()
def R(a,b,n=1):
    global s
    assert s.count(a)==n,(s.count(a),a);s=s.replace(a,b)
R('input group "Telegram"','''input int InpDumpMode = 0;
input double InpDumpPct = 3.0;
input int InpDumpHours = 48;
input double InpDipStep = 3.0;
input int InpDipAdds = 2;
input double InpDipSL = 3.0;
input double InpDipTrail = 2.0;
input bool InpDipAvg = false;
input group "Telegram"''')
R('double RungPrice(const int d, const double first, const double step, const int k) { return first * (1.0 - Sign(d) * k * step / 100.0); }','''bool g_dip[2] = {false,false};
bool g_dump = false;
int Adds(const int d) { return g_dip[d] ? InpDipAdds : InpMaxDCAOrders; }
double DipOff(const int k)
  {
   if(!InpDipAvg) return k * InpDipStep;
   double sum = 0, o = 0;
   for(int i = 1; i <= k; i++) { o = sum / i + InpDipStep; sum += o; }
   return k == 0 ? 0 : o;
  }
double TrailPct(const int d, const double step) { return g_dip[d] ? InpDipTrail : InpTrailSteps * step; }
double RungPrice(const int d, const double first, const double step, const int k) { return first * (1.0 - Sign(d) * (g_dip[d] ? DipOff(k) : k * step) / 100.0); }''')
R('{ return TickRound(first * (1.0 - Sign(d) * step * (InpMaxDCAOrders + InpSLSteps) / 100.0)); }','{ return TickRound(first * (1.0 - Sign(d) * (g_dip[d] ? DipOff(InpDipAdds) + InpDipSL : step * (InpMaxDCAOrders + InpSLSteps)) / 100.0)); }')
R('for(adds = InpMaxDCAOrders; adds >= 0','for(adds = Adds(d); adds >= 0')
R('InpLockPct + InpTrailSteps * step :','InpLockPct + TrailPct(d, step) :')
R('s.avg * InpTrailSteps * step / 100.0','s.avg * TrailPct(d, step) / 100.0')
R('   if(!TrendOK(d)) { if(g_why == "")','''   g_dip[d] = false;
   if(InpDumpMode > 0 && g_dump && (InpDumpMode != 4 || TrendOK(0)))
     {
      if(d == 1) { g_why = "BTC har dumpet"; return; }
      if(InpDumpMode > 1)
        {
         if(g_r[1].placed > 0) { if(InpDumpMode == 2) { g_r[1].closing = true; SaveRound(1); } return; }
         g_dip[0] = true;
        }
     }
   if(InpDumpMode > 1 && d == 1 && g_r[0].placed > 0 && g_dip[0]) { g_why = "venter paa long"; return; }
   if(!g_dip[d] && !TrendOK(d)) { if(g_why == "")''')
R('   g_er = move > 0','''   UpdateDump();
   g_er = move > 0''')
R('void UpdateSignal()\n','void UpdateDump();\nvoid UpdateSignal()\n')
s+="""
void UpdateDump()
  {
   MqlRates r[];
   if(InpDumpMode <= 0 || CopyRates(_Symbol, PERIOD_H1, 1, InpDumpHours, r) != InpDumpHours) return;
   double top = Bid();
   for(int i = 0; i < InpDumpHours; i++) top = MathMax(top, r[i].high);
   g_dump = Bid() <= top * (1.0 - InpDumpPct / 100.0);
  }
"""
R('''Print("WZ_DCA: ", Name(d), (k == 0 ? " ny runde''','''Print("WZ_DCA: ", (g_dip[d] ? "DIP" : "NRM"), Name(d), (k == 0 ? " ny runde''')
open('dp/D.mq5','w').write(s)
