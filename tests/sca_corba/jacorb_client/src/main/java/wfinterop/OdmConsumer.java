// OdmConsumer - a CosEventComm::PushConsumer served by the JacORB client (WP-G), connected to
// the server's ODM_Channel through CosEventChannelAdmin.
//
// No stub of CosEventComm or CosEventChannelAdmin is compiled into the client: the consumer is a
// DSI servant (org.omg.PortableServer.DynamicImplementation) and the channel is driven through
// DII requests, so the client compiles from the IDL of any generated tree. A received
// StandardEvent::ComponentChangeEventType is decoded from its CORBA::Any with the TypeCode the
// Any carries (member and enumerator names come from the TypeCode, not from Java classes).
package wfinterop;

import java.util.ArrayList;
import java.util.List;

import org.omg.CORBA.Any;
import org.omg.CORBA.ARG_IN;
import org.omg.CORBA.BAD_OPERATION;
import org.omg.CORBA.NVList;
import org.omg.CORBA.ORB;
import org.omg.CORBA.Request;
import org.omg.CORBA.ServerRequest;
import org.omg.CORBA.StructMember;
import org.omg.CORBA.TCKind;
import org.omg.CORBA.TypeCode;
import org.omg.CORBA.UnknownUserException;
import org.omg.CORBA.portable.InputStream;
import org.omg.PortableServer.DynamicImplementation;
import org.omg.PortableServer.POA;
import org.omg.PortableServer.POAHelper;

final class OdmConsumer extends DynamicImplementation {

    static final String PUSH_CONSUMER = "IDL:omg.org/CosEventComm/PushConsumer:1.0";
    static final String CONSUMER_ADMIN = "IDL:omg.org/CosEventChannelAdmin/ConsumerAdmin:1.0";
    static final String PROXY_PUSH_SUPPLIER = "IDL:omg.org/CosEventChannelAdmin/ProxyPushSupplier:1.0";
    static final String ALREADY_CONNECTED = "IDL:omg.org/CosEventChannelAdmin/AlreadyConnected:1.0";
    static final String COMPONENT_CHANGE_SUFFIX = "/ComponentChangeEventType:1.0";

    private final ORB orb;
    private final List<String> events = new ArrayList<>();
    private int pushes = 0;
    private boolean disconnected = false;
    private org.omg.CORBA.Object self;
    private org.omg.CORBA.Object proxy;

    OdmConsumer(ORB orb) {
        this.orb = orb;
    }

    // ------------------------------------------------------------------ the servant (DSI)

    @Override
    public String[] _all_interfaces(POA poa, byte[] objectId) {
        return new String[] {PUSH_CONSUMER};
    }

    @Override
    public void invoke(ServerRequest request) {
        String op = request.operation();
        if (op.equals("push")) {
            NVList args = orb.create_list(1);
            Any holder = orb.create_any();
            holder.type(orb.get_primitive_tc(TCKind.tk_any));
            args.add_value("data", holder, ARG_IN.value);
            request.arguments(args);
            Any data;
            try {
                data = args.item(0).value().extract_any();
            } catch (org.omg.CORBA.Bounds e) {
                throw new BAD_OPERATION("push without its argument");
            }
            String text = decode(data);
            synchronized (this) {
                ++pushes;
                if (text != null) {
                    events.add(text);
                }
                notifyAll();
            }
        } else if (op.equals("disconnect_push_consumer")) {
            request.arguments(orb.create_list(0));
            synchronized (this) {
                disconnected = true;
                notifyAll();
            }
        } else {
            throw new BAD_OPERATION("CosEventComm::PushConsumer has no operation '" + op + "'");
        }
    }

    // "ComponentChangeEventType <change> <identifier> (<type>) from <producerId>", or null when
    // the Any holds another type.
    static String decode(Any data) {
        try {
            TypeCode tc = data.type();
            while (tc.kind() == TCKind.tk_alias) {
                tc = tc.content_type();
            }
            if (tc.kind() != TCKind.tk_struct || !tc.id().endsWith(COMPONENT_CHANGE_SUFFIX)) {
                return null;
            }
            // struct ComponentChangeEventType { string producerId; ComponentChangeType componentChange;
            //                                   CF::ComponentType domainComponent; }
            // struct CF::ComponentType { string identifier; string profile; ComponentEnumType type; ... }
            TypeCode changeTc = tc.member_type(1);
            TypeCode componentTc = tc.member_type(2);
            TypeCode kindTc = componentTc.member_type(2);
            InputStream in = data.create_input_stream();
            String producer = in.read_string();
            int change = in.read_ulong();
            String identifier = in.read_string();
            in.read_string();   // profile
            int kind = in.read_ulong();
            return "ComponentChangeEventType " + changeTc.member_name(change) + " " + identifier + " ("
                    + kindTc.member_name(kind) + ") from " + producer;
        } catch (org.omg.CORBA.UserException | org.omg.CORBA.SystemException e) {
            return "undecodable event: " + e;
        }
    }

    // ------------------------------------------------------------------ the channel (DII)

    private static TypeCode objref(ORB orb, String id, String name) {
        return orb.create_interface_tc(id, name);
    }

    // One request with an object result; a user exception is raised as UnknownUserException.
    private org.omg.CORBA.Object call(org.omg.CORBA.Object target, String op, TypeCode result) throws Exception {
        Request r = target._request(op);
        r.set_return_type(result);
        r.invoke();
        Exception e = r.env().exception();
        if (e != null) {
            throw e;
        }
        return r.return_value().extract_Object();
    }

    // EventChannel.for_consumers -> ConsumerAdmin.obtain_push_supplier -> connect_push_consumer.
    String connect(org.omg.CORBA.Object channel) throws Exception {
        POA root = POAHelper.narrow(orb.resolve_initial_references("RootPOA"));
        root.the_POAManager().activate();
        self = root.servant_to_reference(this);
        org.omg.CORBA.Object admin = call(channel, "for_consumers", objref(orb, CONSUMER_ADMIN, "ConsumerAdmin"));
        proxy = call(admin, "obtain_push_supplier", objref(orb, PROXY_PUSH_SUPPLIER, "ProxyPushSupplier"));
        connectProxy();
        return "for_consumers, obtain_push_supplier, connect_push_consumer (DSI servant, DII requests)";
    }

    // ProxyPushSupplier.connect_push_consumer(this); raises CosEventChannelAdmin::AlreadyConnected
    // as UnknownUserException when the proxy has a consumer already.
    void connectProxy() throws Exception {
        Request r = proxy._request("connect_push_consumer");
        r.add_in_arg().insert_Object(self, objref(orb, PUSH_CONSUMER, "PushConsumer"));
        r.exceptions().add(orb.create_exception_tc(ALREADY_CONNECTED, "AlreadyConnected", new StructMember[0]));
        r.exceptions().add(orb.create_exception_tc("IDL:omg.org/CosEventChannelAdmin/TypeError:1.0", "TypeError",
                new StructMember[0]));
        r.invoke();
        Exception e = r.env().exception();
        if (e != null) {
            throw e;
        }
    }

    // The repository id of the user exception a DII request raised.
    static String userExceptionId(Exception e) {
        if (e instanceof UnknownUserException) {
            try {
                return ((UnknownUserException) e).except.type().id();
            } catch (org.omg.CORBA.TypeCodePackage.BadKind bad) {
                return "?";
            }
        }
        return null;
    }

    // ProxyPushSupplier.disconnect_push_supplier: the channel stops pushing to this consumer.
    int disconnect() throws Exception {
        Request r = proxy._request("disconnect_push_supplier");
        r.set_return_type(orb.get_primitive_tc(TCKind.tk_void));
        r.invoke();
        Exception e = r.env().exception();
        if (e != null) {
            throw e;
        }
        synchronized (this) {
            return pushes;
        }
    }

    // The first event that starts with `prefix`, waiting at most `ms` milliseconds; null when none came.
    synchronized String waitFor(String prefix, long ms) throws InterruptedException {
        long end = System.currentTimeMillis() + ms;
        for (;;) {
            for (String e : events) {
                if (e.startsWith(prefix)) {
                    return e;
                }
            }
            long left = end - System.currentTimeMillis();
            if (left <= 0) {
                return null;
            }
            wait(left);
        }
    }

    synchronized String received() {
        return pushes + " push(es)" + (events.isEmpty() ? "" : ", " + String.join("; ", events))
                + (disconnected ? ", disconnected by the channel" : "");
    }
}
