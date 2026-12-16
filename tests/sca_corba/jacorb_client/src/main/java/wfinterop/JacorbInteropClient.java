// JacorbInteropClient - a CORBA client written against a second, independent ORB (JacORB,
// Java) that drives a WaveForge server built with omniORB (C++) through the generated IDL.
//
// The scenario mirrors the generated client gen/sca_corba/client/sca_corba_client.cpp
// (scenario "full"), with the same object and property names:
//
//   resolve the WFRemote::WaveformApplication of the IOR file, read its identifier and name,
//   list the component objects, application.initialize, query every property of the
//   application, configure one property through a component object and read it back, three
//   requests that must be refused with their CF user exception, application.start, wait for
//   the traffic, stop and start one component, application.stop, application.releaseObject
//   (the server then ends and writes its WF_RESULT line).
//   With a "fileManager" line in the IOR file (WP-G) it also lists /domain/*.sad.xml through
//   CF::FileManager; the stubs of CF_framework.idl are then used through reflection, so the
//   client compiles without them too.
//   With an "ODM_Channel" line (WP-G) a CosEventComm::PushConsumer of this client (OdmConsumer:
//   a DSI servant, connected through DII requests on CosEventChannelAdmin) receives the
//   ComponentChangeEventType ADDED that application.initialize publishes; connecting it twice
//   is refused with CosEventChannelAdmin::AlreadyConnected.
//
// Usage: JacorbInteropClient <ior-file> [--frames N] [--component ID] [--timeout-ms MS]
//
// One line per step ("[ n] <step> ok|FAILED  <detail>"), then "RESULT ok" or "RESULT failed".
// Exit code 0 only with "RESULT ok".
package wfinterop;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;

import org.omg.CORBA.Any;
import org.omg.CORBA.ORB;
import org.omg.CORBA.TCKind;
import org.omg.CORBA.TypeCode;

import CF.ControllableInterface;
import CF.ControllableInterfaceHelper;
import CF.DataType;
import CF.PortAccessor;
import CF.PortAccessorHelper;
import CF.PortAccessorPackage.ConnectionIdType;
import CF.PortAccessorPackage.ConnectionType;
import CF.PortAccessorPackage.ConnectionsHolder;
import CF.PortAccessorPackage.InvalidPort;
import CF.PropertiesHolder;
import CF.PropertySet;
import CF.PropertySetHelper;
import CF.PropertySetPackage.InvalidConfiguration;
import CF.UnknownProperties;
import WFRemote.ComponentEntry;
import WFRemote.WaveformApplication;
import WFRemote.WaveformApplicationHelper;

public final class JacorbInteropClient {

    private interface Body {
        String run() throws Exception;
    }

    private static final class Failure extends Exception {
        Failure(String what) {
            super(what);
        }
    }

    private static int step = 0;
    private static boolean failed = false;
    private static ORB orb;

    private static void line(String name, boolean ok, String detail) {
        ++step;
        System.out.printf("[%2d] %-34s %s%s%s%n", step, name, ok ? "ok" : "FAILED",
                detail.isEmpty() ? "" : "  ", detail);
        System.out.flush();
        if (!ok) {
            failed = true;
        }
    }

    private static boolean step(String name, Body body) {
        try {
            line(name, true, body.run());
            return true;
        } catch (Exception e) {
            line(name, false, describe(e));
            if (System.getenv("WF_JACORB_TRACE") != null) {
                e.printStackTrace(System.out);
            }
            return false;
        }
    }

    // A request that must raise the CORBA user exception `expected` (Java class of the IDL mapping).
    private static void refused(String name, Class<? extends Exception> expected, String idlName, Body body) {
        try {
            body.run();
            line(name, false, "expected " + idlName + ", the request was accepted");
        } catch (Exception e) {
            boolean ok = expected.isInstance(e);
            line(name, ok, ok ? "refused as expected: " + describe(e) : "expected " + idlName + ", got " + describe(e));
        }
    }

    private static String describe(Exception e) {
        if (e instanceof InvalidConfiguration) {
            InvalidConfiguration x = (InvalidConfiguration) e;
            return "CF::PropertySet::InvalidConfiguration: " + x.msg + " [invalidProperties: " + ids(x.invalidProperties) + "]";
        }
        if (e instanceof UnknownProperties) {
            return "CF::UnknownProperties [" + ids(((UnknownProperties) e).invalidProperties) + "]";
        }
        if (e instanceof InvalidPort) {
            return "CF::PortAccessor::InvalidPort";
        }
        if (e instanceof Failure) {
            return e.getMessage();
        }
        return e.getClass().getName() + (e.getMessage() == null ? "" : ": " + e.getMessage());
    }

    private static String ids(DataType[] list) {
        StringBuilder out = new StringBuilder();
        for (DataType d : list) {
            out.append(out.length() == 0 ? "" : " ").append(d.id);
        }
        return out.toString();
    }

    // ------------------------------------------------------------------ values in CORBA::Any

    private static String show(Any a) {
        TypeCode tc = a.type();
        try {
            while (tc.kind() == TCKind.tk_alias) {
                tc = tc.content_type();
            }
        } catch (org.omg.CORBA.TypeCodePackage.BadKind e) {
            return "?";
        }
        switch (tc.kind().value()) {
            case TCKind._tk_boolean: return Boolean.toString(a.extract_boolean());
            case TCKind._tk_octet: return Integer.toString(a.extract_octet() & 0xff);
            case TCKind._tk_short: return Short.toString(a.extract_short());
            case TCKind._tk_ushort: return Integer.toString(a.extract_ushort() & 0xffff);
            case TCKind._tk_long: return Integer.toString(a.extract_long());
            case TCKind._tk_ulong: return Long.toString(a.extract_ulong() & 0xffffffffL);
            case TCKind._tk_longlong: return Long.toString(a.extract_longlong());
            case TCKind._tk_ulonglong: return Long.toUnsignedString(a.extract_ulonglong());
            case TCKind._tk_float: return Float.toString(a.extract_float());
            case TCKind._tk_double: return Double.toString(a.extract_double());
            case TCKind._tk_string: return a.extract_string();
            case TCKind._tk_null: return "(none)";
            default: return "<" + tc.kind().value() + ">";
        }
    }

    // A value of the integer kind of `like` (the generated server checks the type).
    private static Any integer(Any like, long value) throws Failure {
        Any a = orb.create_any();
        int kind = like.type().kind().value();
        switch (kind) {
            case TCKind._tk_octet: a.insert_octet((byte) value); break;
            case TCKind._tk_short: a.insert_short((short) value); break;
            case TCKind._tk_ushort: a.insert_ushort((short) value); break;
            case TCKind._tk_long: a.insert_long((int) value); break;
            case TCKind._tk_ulong: a.insert_ulong((int) value); break;
            case TCKind._tk_longlong: a.insert_longlong(value); break;
            case TCKind._tk_ulonglong: a.insert_ulonglong(value); break;
            default: throw new Failure("not an integer property (TCKind " + kind + ")");
        }
        return a;
    }

    private static DataType[] one(String id, Any value) {
        return new DataType[] {new DataType(id, value)};
    }

    private static Any queryOne(PropertySet target, String id) throws Exception {
        PropertiesHolder list = new PropertiesHolder(one(id, orb.create_any()));
        target.query(list);
        if (list.value.length != 1) {
            throw new Failure("query of '" + id + "' returned " + list.value.length + " entries");
        }
        return list.value[0].value;
    }

    private static String jacorbVersion() {
        Package p = org.jacorb.orb.ORB.class.getPackage();
        String v = p == null ? null : p.getImplementationVersion();
        return v == null ? "unknown" : v;
    }

    // ------------------------------------------------------------------ main

    public static void main(String[] args) throws Exception {
        String iorFile = null;
        long frames = 300;
        String componentId = "modem";
        long timeoutMs = 60000;
        for (int n = 0; n < args.length; ++n) {
            switch (args[n]) {
                case "--frames": frames = Long.parseLong(args[++n]); break;
                case "--component": componentId = args[++n]; break;
                case "--timeout-ms": timeoutMs = Long.parseLong(args[++n]); break;
                default:
                    if (args[n].startsWith("--") || iorFile != null) {
                        System.err.println("usage: JacorbInteropClient <ior-file> [--frames N] [--component ID] [--timeout-ms MS]");
                        System.exit(2);
                    }
                    iorFile = args[n];
            }
        }
        if (iorFile == null) {
            System.err.println("usage: JacorbInteropClient <ior-file> [--frames N] [--component ID] [--timeout-ms MS]");
            System.exit(2);
        }

        Properties props = new Properties();
        props.setProperty("org.omg.CORBA.ORBClass", "org.jacorb.orb.ORB");
        props.setProperty("org.omg.CORBA.ORBSingletonClass", "org.jacorb.orb.ORBSingleton");
        orb = ORB.init(new String[0], props);
        int code = 1;
        try {
            code = run(iorFile, frames, componentId, timeoutMs) ? 0 : 1;
        } finally {
            orb.shutdown(false);
            orb.destroy();
        }
        System.out.println(code == 0 ? "RESULT ok" : "RESULT failed");
        System.exit(code);
    }

    // CF::FileManager::list through the JacORB stubs of CF_framework.idl, found by reflection.
    private static String listDomain(String ior) throws Exception {
        Class<?> helper;
        try {
            helper = Class.forName("CF.FileManagerHelper");
        } catch (ClassNotFoundException e) {
            throw new Failure("the server serves a fileManager, but CF_framework.idl was not compiled into this client");
        }
        Object manager = helper.getMethod("narrow", org.omg.CORBA.Object.class).invoke(null, orb.string_to_object(ior));
        Object[] files = (Object[]) manager.getClass().getMethod("list", String.class).invoke(manager, "/domain/*.sad.xml");
        if (files.length != 1) {
            throw new Failure("expected one software assembly, found " + files.length);
        }
        Object info = files[0];
        String name = (String) info.getClass().getField("name").get(info);
        long size = info.getClass().getField("size").getLong(info);
        if (size <= 0) {
            throw new Failure(name + " is empty");
        }
        return name + " (" + size + " octets)";
    }

    private static boolean run(String iorFile, long frames, String componentId, long timeoutMs) throws Exception {
        // The file of the server: one "<name> IOR:..." line per object; "application" is the assembly.
        String found = null;
        String fileManagerIor = null;
        String odmChannelIor = null;
        for (String l : Files.readAllLines(Paths.get(iorFile), StandardCharsets.US_ASCII)) {
            String[] parts = l.trim().split("\\s+");
            if (parts.length == 2 && parts[0].equals("application")) {
                found = parts[1];
            }
            if (parts.length == 2 && parts[0].equals("fileManager")) {
                fileManagerIor = parts[1];
            }
            if (parts.length == 2 && parts[0].equals("ODM_Channel")) {
                odmChannelIor = parts[1];
            }
        }
        if (found == null) {
            line("resolve application", false, "no application reference in '" + iorFile + "'");
            return false;
        }
        final String ior = found;
        final WaveformApplication[] app = new WaveformApplication[1];
        final String orbClass = orb.getClass().getName();
        if (!step("resolve application", () -> {
                app[0] = WaveformApplicationHelper.narrow(orb.string_to_object(ior));
                return "WFRemote::WaveformApplication through " + orbClass + " (JacORB " + jacorbVersion() + ")";
            })) {
            return false;
        }
        final WaveformApplication a = app[0];
        step("application.identifier", () -> a.identifier());
        step("application.name", () -> a.name());

        final List<ComponentEntry> components = new ArrayList<>();
        final ComponentEntry[] chosen = new ComponentEntry[1];
        if (!step("application.components", () -> {
                StringBuilder text = new StringBuilder();
                for (ComponentEntry e : a.components()) {
                    components.add(e);
                    text.append(text.length() == 0 ? "" : " ").append(e.identifier).append('(').append(e.kind).append(')');
                    if (e.identifier.equals(componentId)) {
                        chosen[0] = e;
                    }
                }
                if (chosen[0] == null) {
                    throw new Failure("no component '" + componentId + "' in: " + text);
                }
                return text.toString();
            })) {
            return false;
        }
        if (fileManagerIor != null) {
            final String fm = fileManagerIor;
            step("FileManager.list /domain/*.sad.xml", () -> listDomain(fm));
        }
        final OdmConsumer odm = odmChannelIor == null ? null : new OdmConsumer(orb);
        if (odm != null) {
            final String channel = odmChannelIor;
            if (step("ODM_Channel connect_push_consumer", () -> odm.connect(orb.string_to_object(channel)))) {
                step("connect_push_consumer again", () -> {
                    try {
                        odm.connectProxy();
                    } catch (Exception e) {
                        if (OdmConsumer.ALREADY_CONNECTED.equals(OdmConsumer.userExceptionId(e))) {
                            return "refused as expected: CosEventChannelAdmin::AlreadyConnected";
                        }
                        throw e;
                    }
                    throw new Failure("expected CosEventChannelAdmin::AlreadyConnected, the request was accepted");
                });
            }
        }
        final ComponentEntry c = chosen[0];
        final PropertySet props = PropertySetHelper.narrow(c.componentObject);
        final ControllableInterface control = ControllableInterfaceHelper.narrow(c.componentObject);
        final PortAccessor ports = PortAccessorHelper.narrow(c.componentObject);

        if (!step("application.initialize", () -> {
                a.initialize();
                return "";
            })) {
            return false;
        }
        if (odm != null) {
            final long wait = timeoutMs;
            step("ODM_Channel event", () -> {
                String got = odm.waitFor("ComponentChangeEventType ADDED ", wait);
                if (got == null) {
                    throw new Failure("no ComponentChangeEventType ADDED within " + wait + " ms: " + odm.received());
                }
                return got;
            });
        }
        step("query application (all)", () -> {
            PropertiesHolder all = new PropertiesHolder(new DataType[0]);
            a.query(all);
            if (all.value.length == 0) {
                throw new Failure("no property returned");
            }
            return all.value.length + " properties, first " + all.value[0].id + "=" + show(all.value[0].value);
        });
        final String total = "total_frames";
        final long want = frames;
        step("configure " + c.identifier + "." + total + "=" + frames, () -> {
            Any before = queryOne(props, total);
            props.configure(one(total, integer(before, want)));
            String now = show(queryOne(props, total));
            if (!now.equals(Long.toString(want))) {
                throw new Failure("query returns " + now + " after configure");
            }
            return "query returns " + now + " (was " + show(before) + ")";
        });
        refused("configure unknown property of " + c.identifier, InvalidConfiguration.class,
                "CF::PropertySet::InvalidConfiguration", () -> {
                    Any v = orb.create_any();
                    v.insert_ulong(1);
                    props.configure(one("wf_no_such_property", v));
                    return "";
                });
        refused("query unknown property of " + c.identifier, UnknownProperties.class, "CF::UnknownProperties",
                () -> show(queryOne(props, "wf_no_such_property")));
        refused("getProvidesPorts with an unknown port on " + c.identifier, InvalidPort.class,
                "CF::PortAccessor::InvalidPort", () -> {
                    ConnectionsHolder list = new ConnectionsHolder(new ConnectionType[] {
                        new ConnectionType(new ConnectionIdType("", "wf_no_such_port"), null)});
                    ports.getProvidesPorts(list);
                    return "";
                });

        if (!step("application.start", () -> {
                a.start();
                StringBuilder text = new StringBuilder("started:");
                for (ComponentEntry e : components) {
                    if (!ControllableInterfaceHelper.narrow(e.componentObject).started()) {
                        throw new Failure(e.identifier + " does not report started");
                    }
                    text.append(' ').append(e.identifier);
                }
                return text.toString();
            })) {
            step("application.releaseObject", () -> {
                a.releaseObject();
                return "the server ends";
            });
            return false;
        }
        final String expectId = c.identifier + ".frames_ok";
        final long limit = timeoutMs;
        step("wait for traffic", () -> {
            long begin = System.currentTimeMillis();
            for (;;) {
                String got = show(queryOne(a, expectId));
                if (got.equals(Long.toString(want))) {
                    return expectId + "=" + got + " after " + (System.currentTimeMillis() - begin) + " ms";
                }
                if (System.currentTimeMillis() - begin >= limit) {
                    throw new Failure("not reached within " + limit + " ms: " + expectId + "=" + got);
                }
                Thread.sleep(20);
            }
        });
        step("query " + c.identifier + " (counters)", () -> {
            PropertiesHolder all = new PropertiesHolder(new DataType[0]);
            props.query(all);
            StringBuilder text = new StringBuilder();
            for (DataType d : all.value) {
                if (d.id.startsWith("frames_")) {
                    text.append(text.length() == 0 ? "" : " ").append(d.id).append('=').append(show(d.value));
                }
            }
            return text.toString();
        });
        step(c.identifier + ".stop", () -> {
            control.stop();
            if (control.started()) {
                throw new Failure(c.identifier + " still reports started");
            }
            return "started=false";
        });
        step(c.identifier + ".start again", () -> {
            control.start();
            if (!control.started()) {
                throw new Failure(c.identifier + " does not report started");
            }
            return "started=true";
        });
        step("application.stop", () -> {
            a.stop();
            if (a.started()) {
                throw new Failure("the application still reports started");
            }
            return "";
        });
        if (odm != null) {
            step("ODM_Channel disconnect_push_supplier", () -> odm.disconnect() + " event(s) received");
        }
        step("application.releaseObject", () -> {
            a.releaseObject();
            return "the server ends";
        });
        return !failed;
    }
}
