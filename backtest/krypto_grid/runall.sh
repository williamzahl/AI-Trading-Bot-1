S="0.5 1 2 4"
./lab BTC 0.0 1 noswap $S
./lab BTC 0.025 1 pepper $S; ./lab ETH 0.13 1 pepper $S
for c in SOL XRP BNB ADA DOGE LTC LINK AVAX DOT BCH; do ./lab $c 0.3 1 pepper $S; done
for c in BTC ETH SOL XRP BNB ADA DOGE LTC LINK AVAX DOT BCH; do ./lab $c 0.2 1 noswap2 $S; done
./lab NAS100 0.008 0 pepper 0.15 0.3 0.6 1.2; ./lab US500 0.008 0 pepper 0.15 0.3 0.6 1.2
