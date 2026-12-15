using System;

namespace FlightWall.Share
{
    internal static class PairFlightWall
    {
        private static int Main(string[] args)
        {
            try
            {
                if (args.Length == 1 && args[0] == "--check")
                {
                    Pairing.Load(Pairing.FileName);
                    Console.WriteLine("Desktop share pairing is readable for this Windows user.");
                    return 0;
                }
                if (args.Length != 1 || !Console.IsInputRedirected)
                {
                    Console.Error.WriteLine("Supply the HTTPS Companion URL and pipe one share token through standard input.");
                    return 2;
                }
                var pairing = new Pairing(args[0], Console.ReadLine());
                if (Console.ReadLine() != null) throw new FormatException();
                pairing.Save(Pairing.FileName);
                Console.WriteLine("Flight Wall sharing is paired for this Windows user.");
                return 0;
            }
            catch (Exception)
            {
                Console.Error.WriteLine("Could not read or save the private pairing. Check the URL, token input and Windows account.");
                return 1;
            }
        }
    }
}
