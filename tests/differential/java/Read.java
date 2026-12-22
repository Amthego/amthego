// Lecteur Java : java Read args|lenient|amt < corpus. "lenient" lit avec Json.parse,
// ce qu'un integrateur faisait avant Json.parseArgs.
import java.io.BufferedReader;
import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.util.List;

public class Read {
    public static void main(String[] a) throws Exception {
        BufferedReader r = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), false, "UTF-8");
        String line;
        while ((line = r.readLine()) != null) {
            Object c = amthe.Json.parse(line);
            if (a[0].equals("amt")) {
                List<?> p = (List<?>) c;
                String x = amthe.Guard.decimal((String) p.get(0)), y = amthe.Guard.decimal((String) p.get(1));
                out.println(x != null && y != null && x.equals(y) ? "eq" : "ne");
                continue;
            }
            String body = (String) c;
            try {
                Object v = a[0].equals("lenient") ? amthe.Json.parse(body) : amthe.Json.parseArgs(body);
                out.println(amthe.Json.argsSha256(v));
            } catch (RuntimeException | StackOverflowError e) {
                out.println("ERR");
            }
        }
        out.flush();
    }
}
